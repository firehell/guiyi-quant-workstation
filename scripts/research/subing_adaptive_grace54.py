"""Independent single-minute expiration policy for frozen JM opening replays."""
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.subing_one_lot.portfolio import required_margin
from guiyi_quant.subing_original.account import OpenRequest, _direction, _known_bounds, _quote
from scripts.research import subing_adaptive_walk51 as walk
from scripts.research import subing_adaptive_training51 as training
from scripts.research.subing_adaptive_report51 import MATRIX

ROOT = walk.f.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-54/grace'
PLAN = '0badcec340f70b35be2a861d1ec37cea42c9443078851a5e7ae3cb917d8d1b4a'
VERSION = 'subing_adaptive54_single_consecutive_open_grace_v1'
MINUTE = timedelta(minutes=1)
WAIT = 'GRACE54_OPEN_QUOTE_WAIT_ONE_MINUTE'
EXPIRED = 'GRACE54_NEXT_SAME_SESSION_MINUTE_UNAVAILABLE'
QUOTE_REJECTED = 'SLIPPAGE_OUTSIDE_BAR'


def require(ok, reason):
    if not ok:
        raise ValueError('GRACE54_' + reason)


def protocol():
    walk.protocol()
    raw = (ROOT / 'docs/research/subing-adaptive-grace54.md').read_bytes()
    fixed, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(fixed).hexdigest() == PLAN, 'PLAN')


@dataclass(frozen=True)
class Grace:
    due: datetime
    trading_day: date
    session: datetime
    request: OpenRequest

    def matches(self, row):
        bar = row.execution.bar
        return row.active_rank1 and (bar.physical_contract, bar.bar_end, bar.trading_day, bar.session_open_at) == (
            self.request.contract, self.due, self.trading_day, self.session)


def quote_record(row, request, ticks):
    bar, terms = row.execution.bar, row.execution.facts
    quote, reason = _quote(row, request.side, True, ticks)
    return dict(at=bar.bar_end, source=bar.source_identity, terms=terms.source_id, quote=quote,
                open=bar.open, low=bar.low, high=bar.high, close=bar.close, volume=bar.volume,
                minimum=row.minimum_order, maximum=row.maximum_order, quote_reason=reason)


class Account(walk.base.p9.Account):
    def __post_init__(self):
        super().__post_init__()
        self._grace_intent = None
        self._grace_pending = {}
        self.grants = {}

    def _grant_if_only_quote_blocks(self, row, request):
        bar, facts = row.execution.bar, row.execution.facts
        if not self._eligible(row, request.confirmed_at) or self._gate(request.product):
            return None
        window = self._active_session(bar)
        due = bar.bar_end + MINUTE
        if (window is None or due > window.end or bar.bar_end == bar.session_close_at or not row.active_rank1
                or self.rank1.get(request.product) != request.contract):
            return None
        price, reason = _quote(row, request.side, True, self.policy.slippage_ticks)
        if reason != QUOTE_REJECTED or _known_bounds(row, request.quantity) or bar.volume < request.quantity:
            return None
        direction = _direction(request.side)
        gap = direction * (price-request.risk_stop)
        cost = (facts.fees.amount('open', price, facts.multiplier)*self.policy.fee_factor
                + facts.tick_size*self.policy.slippage_ticks*facts.multiplier)*request.quantity
        projected = self.equity() - cost
        margin = self.margin() + request.quantity*required_margin(price, facts, request.side)
        if (gap <= 0 or not self._within_trade_budget(request, gap*facts.multiplier*request.quantity+cost)
                or margin > projected*self.policy.margin_fraction):
            return None
        # The native P6 path independently verifies the current close, the
        # original protection levels and the current exact physical terms.
        return Grace(due, bar.trading_day, window.start, request)

    def _event(self, decision, contract, at, status, reason):
        intent = self._grace_intent
        if (intent is not None and decision == intent.request.decision_id and
                (status, reason) == ('REJECTED', QUOTE_REJECTED)):
            require(contract not in self.pending_opens and decision not in self.grants, 'RETAIN_ORIGINAL')
            self._grace_pending[decision] = intent
            self.pending_opens[contract] = intent.request
            self.grants[decision] = dict(contract=contract, side=intent.request.side, quantity=intent.request.quantity,
                                        known_at=intent.request.confirmed_at, stop=intent.request.risk_stop,
                                        initial=self._initial_quote, due=intent.due,
                                        trading_day=intent.trading_day, session=intent.session)
            return super()._event(decision, contract, at, 'WAITING', WAIT)
        return super()._event(decision, contract, at, status, reason)

    def _fill_open(self, row, received):
        contract = row.execution.bar.physical_contract
        request = self.pending_opens[contract]
        identity = request.decision_id
        if identity in self._grace_pending:
            grant = self._grace_pending.pop(identity)
            require(grant.request == request, 'RETRY_IDENTITY')
            if not grant.matches(row):
                self._expire(request, received)
                return
            self.grants[identity]['retry'] = quote_record(row, request, self.policy.slippage_ticks)
            super()._fill_open(row, received)
            if self.pending_opens.get(contract) == request:
                self._expire(request, received)
            return
        self._grace_intent = self._grant_if_only_quote_blocks(row, request)
        if self._grace_intent is not None:
            self._initial_quote = quote_record(row, request, self.policy.slippage_ticks)
        try:
            super()._fill_open(row, received)
        finally:
            self._grace_intent = None

    def _expire(self, request, received):
        del self.pending_opens[request.contract]
        self._event(request.decision_id, request.contract, received, 'EXPIRED', EXPIRED)

    def _minute_batch(self, rows):
        super()._minute_batch(rows)
        for decision, grant in tuple(self._grace_pending.items()):
            if self.pending_opens.get(grant.request.contract) != grant.request:
                self._grace_pending.pop(decision)
            elif self.last_at >= grant.due:
                raise ValueError('GRACE54_COMPLETE_MARK_WITHOUT_NATIVE_OPEN_CHECK')


class Replay(walk.Replay):
    def __init__(self, number, ex, physical, cost, arm, scales):
        super().__init__(number, ex, physical, cost, arm, scales, training.POLICY)
        self.policy += ':' + VERSION + ':' + PLAN
        book = self.book
        self.book = Account(walk.payload_hash((book.run_id, self.policy)), book.policy, calendar=book.calendar)


def grant_report(run):
    book = run.book
    audit = {}
    for event in book.order_events:
        if (event.decision_id in book.grants and
                (event.status, event.reason) != ('WAITING', 'ROLLOVER_OLD_PHYSICAL_POSITION')):
            audit.setdefault(event.decision_id, []).append(event)
    require(not book._grace_pending, 'FOLD_GRACE_PENDING')
    grants = []
    for identity, grant in book.grants.items():
        opened, waited, terminal = audit[identity]
        require(opened.status == 'PENDING' and opened.at == grant['known_at']
                and waited.status == 'WAITING' and waited.reason == WAIT and waited.at == grant['initial']['at']
                and terminal.status in ('REJECTED', 'FILLED', 'EXPIRED', 'CANCELLED')
                and terminal.at >= waited.at
                and grant['due'] == waited.at+MINUTE
                and (terminal.status != 'FILLED' or terminal.at == grant['due'] and 'retry' in grant)
                and ('retry' not in grant or grant['retry']['at'] == grant['due']), 'WAIT_RECEIPT')
        grants.append(dict(grant, decision_id=identity, terminal=terminal.status, reason=terminal.reason,
                           terminal_at=terminal.at))
    return grants


def study(fold):
    protocol()
    execution, physical = walk.prepare(fold)
    scales = training.verdicts(fold)
    results = {}
    for arm in walk.ARMS:
        for cost in walk.f.PROFILES:
            runner = Replay(fold, execution, physical, cost, arm, scales).drive()
            report = walk.audited_report(runner, arm)
            report.update(grace=grant_report(runner), grace_protocol=PLAN, source_matrix=MATRIX)
            digest = walk.base.entry.store(OUTPUT/'accounts', report).stem
            print(fold, arm, cost, len(report['grace']), digest, flush=True)
            results[fold, arm, cost] = digest
    return results


def entered(report):
    requests = {x['request_id']: (x['contract'], x['side'], x['at'])
                for x in report['attempts'] if 'request_id' in x}
    rows = {}
    active = {}
    for fill in report['fills']:
        if fill['action'] == 'OPEN':
            anchor = requests[fill['decision_id']]
            require(anchor not in rows and fill['contract'] not in active, 'ROUND')
            rows[anchor] = []
            active[fill['contract']] = anchor, fill['quantity']
        else:
            anchor, remaining = active[fill['contract']]
            remaining -= fill['quantity']
            if remaining:
                active[fill['contract']] = anchor, remaining
            else:
                del active[fill['contract']]
        rows[anchor].append((fill['fill_at'], fill['action'], fill['quantity'], fill['price']))
    return rows


def compare(base, changed):
    before, after = entered(base), entered(changed)
    added = sorted(after.keys()-before.keys())
    gone = sorted(before.keys()-after.keys())
    different = [key for key in sorted(before.keys() & after.keys()) if before[key] != after[key]]
    anchors = {x['request_id']: (x['contract'], x['side'], x['at'])
               for x in changed['attempts'] if 'request_id' in x}
    delayed = {anchors[g['decision_id']] for g in changed['grace'] if g['terminal'] == 'FILLED'}
    require(delayed <= after.keys(), 'DELAYED_NOT_FILLED')
    cases = dict(added_grace=sorted(set(added)&delayed), added_later=sorted(set(added)-delayed),
                 removed=gone, common_path_changed=different, common_delayed=sorted(delayed & before.keys()))
    return dict(grants=len(changed['grace']), retried=sum('retry' in r for r in changed['grace']),
                delayed_fills=len(delayed), terminal_reasons=Counter(x['reason'] for x in changed['grace']),
                **cases)


def evaluate(ids):
    protocol()
    expected = {(n, a, c) for n in walk.FOLDS for a in walk.ARMS for c in walk.f.PROFILES}
    require(set(ids) == expected and len(set(ids.values())) == len(expected), 'MATRIX')
    parent = walk.f.matched.read(walk.OUTPUT, MATRIX)['results']
    result = {}
    for fold in walk.FOLDS:
        ex = walk.execution.read_fold(walk.TERMS[fold])
        end = next(m for m in reversed(ex.minutes) if m.active_rank1)
        for arm in walk.ARMS:
            for cost in walk.f.PROFILES:
                old_id, new_id = parent[str(fold)]['groups'][arm][cost]['account'], ids[fold, arm, cost]
                original = walk.f.matched.read(walk.OUTPUT/'accounts', old_id)
                changed = walk.f.matched.read(OUTPUT/'accounts', new_id)
                require((changed['fold'], changed['arm'], changed['costs'], changed['grace_protocol'],
                         changed['source_matrix']) == (fold, arm, cost, PLAN, MATRIX)
                        and all(changed[k] == original[k] for k in
                                ('terms', 'fold_sha', 'signals', 'signal_decisions', 'scale', 'factors', 'minute_count'))
                        and [(d['day'], d['settlement']) for d in changed['daily']] ==
                            [(d['day'], d['settlement']) for d in original['daily']], 'PAIR')
                b, s = walk.inspect(original, end), walk.inspect(changed, end)
                result[f'{fold}:{arm}:{cost}'] = dict(base=old_id, candidate=new_id, before=b, after=s,
                                                     settlement_change=s['net']-b['net'],
                                                     close_change=s['close']-b['close'], **compare(original, changed))
    return walk.base.entry.store(OUTPUT, dict(protocol=PLAN, source=MATRIX, comparisons=result))


if __name__ == '__main__':
    print(evaluate({key: value for fold in walk.FOLDS for key, value in study(fold).items()}))
