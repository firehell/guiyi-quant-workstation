"""Replay the registered 15-product window from market-only inputs.

The same-clock stream is the only source of signal opportunities. An opened
single-product report is read for comparison only *after* this run finishes.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, replace
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research import subing_original_integrated as joint


c = joint.c
DT = datetime.fromisoformat
DAY = date.fromisoformat
DAYS = ('2026-02-04', '2026-02-05')
RUN_ID = 'subing-original-shared-12-v1'
PROTOCOL = '5d14cf1b7978cb9ed7f2bd12fc56b59f04717e57d47c14086fa8f236dff51a3a'
SINGLE = 'd52788afe0130a16fc7af3cd1dc0d327f3382a7bd4c30b579fce216015dc8aaf'
OUTPUT = joint.ROOT / 'output/subing-original-shared-12/account-v2'
SEALED_MARKET = '8e0732d13e403f8d5ff16f45465b98e63e0c8ac4b7525cf94484fbe345e68a3c'
CLASSIFICATIONS = '2154b3b08f029662db82ce673f8b446ce751177e78fce5c246bdce9f957d16e9'
MODULE = 'scripts.research.subing_original_shared_replay'


def _calendar(days):
    if set(days) != set(TRADING_PRODUCTS):
        raise ValueError('SHARED_PRODUCT_SET')
    by_end = defaultdict(dict)
    for p in TRADING_PRODUCTS:
        if tuple(d['day'] for d in days[p]) != DAYS:
            raise ValueError('SHARED_TRADING_DAYS')
        for d in days[p]:
            if (d['status'] != 'VERIFIED' or d['rank1'] is not True or d['product'] != p
                    or not d['source_sha256'] or not d['sessions']):
                raise ValueError('SHARED_RANK1_OR_SESSIONS')
            sessions = tuple(c.SessionWindow(DT(s['start']), DT(s['end'])) for s in d['sessions'])
            ends = c.expected_intraday_ends(sessions, '1m')
            if len(ends) != d['count']:
                raise ValueError('SHARED_MARKET_LENGTH')
            for at in ends:
                if p in by_end[at]:
                    raise ValueError('SHARED_DUPLICATE_MINUTE')
                by_end[at][p] = (d['day'], d['contract'])
    if len(by_end) != 1110 or sum(map(len, by_end.values())) != 9810:
        raise ValueError('SHARED_EXPECTED_COVERAGE')
    return sorted(by_end.items())


def _market(record, at, expected):
    if record['kind'] != 'MinuteBatch':
        raise ValueError('SHARED_MARKET_ONLY')
    batch = c.journal._command(record)
    seen = set()
    for minute in batch.rows:
        b = minute.execution.bar
        if (b.product in seen or expected.get(b.product) != (str(b.trading_day), b.physical_contract)
                or b.bar_end != at or b.confirmed_at != at or minute.received_at != at
                or minute.facts_known_at > at or minute.active_rank1 is not True or not b.observation_eligible):
            raise ValueError('SHARED_MARKET_TIME_OR_OWNER')
        seen.add(b.product)
    if seen != expected.keys():
        raise ValueError('SHARED_INCOMPLETE_BATCH')
    return batch


def _settings(data):
    windows = data['days']['jm']
    model = c.entry.load_entry_model(json.loads(c.MODEL.read_bytes()), expected_sha256=c.MODEL_SHA)
    warm, frames = {}, defaultdict(dict)
    for freq in joint.clock.FREQUENCIES:
        rows = data['rows']['jm'][freq]
        warm[freq] = []
        for r in rows:
            if r['contract'] != 'JM2605':
                raise ValueError('SHARED_JM_WARM_CONTRACT')
            if r['trading_day'] < DAYS[0]:
                warm[freq].append(joint.clock._raw(r))
            else:
                at = c.end(r)
                if r['trading_day'] not in DAYS or freq in frames[at]:
                    raise ValueError('SHARED_DUPLICATE_OR_FUTURE_BAR')
                frames[at][freq] = joint.clock._raw(r)
    settings = dict(run_id=RUN_ID, scenario='base', windows=windows, model=c.entry.entry_model_payload(model),
                    warm=warm, since=DAYS[0], through=DAYS[1], contrast=False)
    return settings, frames


def _batch_signals(batch, expected, at):
    if not batch:
        return ()
    seen = set()
    if DT(batch['at']) != at or not batch['events']:
        raise ValueError('SHARED_EMPTY_OR_EARLY_BATCH')
    for signal in batch['events']:
        p, freq = signal['product'], signal['frequency']
        if (expected.get(p) != (batch['trading_day'], signal['contract']) or freq not in joint.clock.FREQUENCIES
                or signal['trading_day'] != batch['trading_day']
                or signal['event_id'] != f"{p}:{signal['contract']}:{freq}:{signal['bar_end']}"
                or (p, freq) in seen or signal['side'] not in ('LONG', 'SHORT') or DT(signal['bar_end']) != at
                or DT(signal['confirmed_at']) != at
                or signal['status'] not in ('OPEN', 'WAIT_EVIDENCE', 'DO_NOT_OPEN', 'OBSERVE')
                or signal['learned']['status'] != signal['status']
                or signal['learned']['reasons'] != signal['reasons']
                or (signal['strict_short'] is not None and (
                    signal['strict_short']['mode'] != 'ORIGINAL_EVIDENCE'
                    or signal['strict_short'].get('intent') is not None or signal['side'] != 'SHORT'))
                or signal['learned']['model_sha256'] != c.MODEL_SHA or signal['learned']['counterfactual']
                or signal['learned']['intent'] is not None):
            raise ValueError('SHARED_INVALID_FORECAST')
        seen.add((p, freq))
    return tuple(sorted(batch['events'], key=lambda item: item['event_id']))


class SharedStream(joint.JointStream):
    def __init__(self, settings):
        super().__init__(settings)
        # The old single-product stream is empty at construction.
        self.account = c.OriginalAccount(RUN_ID, replace(self.account.policy, products=TRADING_PRODUCTS))
        if len(self.account.policy.products) != 15 or self.account.tape:
            raise ValueError('SHARED_COLD_START')
        for w in settings['windows']:
            prior_day = DAY(w['prior_trading_day'])
            current = DAY(w['day'])
            if prior_day >= current or self.prior_days.get(current, prior_day) != prior_day:
                raise ValueError('SHARED_PREV_DAY')
            self.prior_days[current] = prior_day
        if DAY(self.series['1d'].bars[-1]['trading_day']) != self.prior_days[DAY(DAYS[0])]:
            raise ValueError('SHARED_DAILY_PREDECESSOR')
        self.clocks = []
        self.jm_count = 0

    def _consume_jm(self, minute, release, signals):
        at = self.last
        if (self.jm_count >= len(self.calendar)
                or self.calendar[self.jm_count] != (at, str(self.account.day), set(release))
                or any(c.end(r) != at or r['trading_day'] != str(self.account.day) for r in release.values())
                or not self.jm_count and any(c.end(s.bars[-1]) > minute.execution.bar.session_open_at
                                             for s in self.series.values())):
            raise ValueError('SHARED_JM_COVERAGE')
        self.jm_count += 1
        prior = len(self.periods)
        choice = self._review(release, minute) if release else None
        actual = self.periods[-1]['crosses'] if len(self.periods) > prior else []
        if sorted(actual) != sorted((s['frequency'], s['side']) for s in signals if s['product'] == 'jm'):
            raise ValueError('SHARED_JM_CROSS_PARITY')
        control = joint.ledger._event(self.account, self.windows, self.budget, at + joint.TICK,
                                      f'{RUN_ID}:{at.isoformat()}')
        risk = joint.discipline.advance(self.discipline, control)
        self.discipline = risk.state
        if choice:
            matches = [s for s in signals if (s['product'], s['frequency'], s['side']) == ('jm', '15m', 'LONG')]
            if len(matches) != 1 or _wire(asdict(choice[1])) != matches[0]['learned']:
                raise ValueError('SHARED_JM_FULL_MODEL_PARITY')
            self._simulate(choice, minute, risk)
            return self.candidates[-1]['applied']
        return None

    def consume(self, at, batch, signals, release):
        before = len(self.account.order_events)
        self.last = at
        self.state = joint._record_fills(self.account, self.state, batch)
        # This frozen model can only produce fully supported entries in JM 15m.
        # Any change to eligible scopes requires revalidating size, comparability
        # and P4/P5; never pick a winner by serialization or product order.
        proposed = [s for s in signals if s['status'] == 'OPEN']
        if len(proposed) > 1:
            raise ValueError('SHARED_NEEDS_COMPARABLE_SIZING_AND_RANKING')
        if proposed and (proposed[0]['product'], proposed[0]['frequency'], proposed[0]['side']) != (
                'jm', '15m', 'LONG'):
            raise ValueError('SHARED_NEW_ENTRY_SCOPE_NEEDS_OWNER_EVIDENCE')
        jm = next((m for m in batch.rows if m.execution.bar.product == 'jm'), None)
        applied = self._consume_jm(jm, release, signals) if jm else None
        if not jm and (release or proposed):
            raise ValueError('SHARED_MISSING_DECISION_MINUTE')
        self.count += 1
        if signals:
            reviews = []
            for signal in signals:
                product = signal['product']
                mark = self.account.marks[signal['contract']]
                if (mark.execution.bar.bar_end != at or self.account.rank1[product] != signal['contract']):
                    raise ValueError('SHARED_SIGNAL_NO_SAME_CLOCK_MARK')
                reviews.append(dict(
                    event_id=signal['event_id'], product=product, contract=signal['contract'],
                    period=signal['frequency'], side=signal['side'], status=signal['status'],
                    reasons=signal['reasons'], order_bounds=(mark.minimum_order, mark.maximum_order),
                    admission=applied if signal['status'] == 'OPEN' else signal['status'],
                    intent_id=self.candidates[-1].get('simulation_only_intent_id')
                    if signal['status'] == 'OPEN' and applied else None,
                ))
            self.clocks.append(dict(
                at=at, product_count=len({s['product'] for s in signals}), events=[s['event_id'] for s in signals],
                reviews=reviews, proposed=len(proposed), applied=applied,
                ranking='SINGLE_MODEL_OPEN' if proposed else 'NO_MODEL_OPEN',
            ))
        self.path = payload_hash([self.path, at, self.account.day, self.account.day_start, self.account.valuation(),
                                  self.state.quantity, len(self.account.fills), len(self.account.order_events),
                                  [(s['event_id'], s['status']) for s in signals], applied])
        tags = {event.status + ':' + event.reason for event in self.account.order_events[before:]}
        if at == self.windows[self.account.day][-1].end:
            tags.add('CLOSE:' + str(self.account.day))
        if self.state.quantity:
            tags.add('HOLD:' + str(self.state.quantity))
        if self.state.quantity and jm is None:
            tags.add('HOLD_DURING_OTHER_SESSION')
        novel = tags.difference(self.first)
        if novel:
            digest = self.fingerprint()
            for key in sorted(novel):
                self.first[key] = (self.count, at, digest)

    def fingerprint(self):
        return payload_hash((super().fingerprint(), self.clocks, self.count, self.jm_count))


def run(data, signals, *, until=None):
    joint.clock.inputs.old.read(joint.ROOT / 'docs/research/subing-original-shared-protocol.md', PROTOCOL)
    if (signals['model_sha256'] != c.MODEL_SHA or signals['market_payload_sha256'] != joint.clock.DIGEST(data)
            or signals['summary']['orders'] or signals['summary']['fills'] or signals['executable']
            or until is None and (signals['market_payload_sha256'] != SEALED_MARKET
                                   or payload_hash(signals) != CLASSIFICATIONS)
            or until is not None and (not signals['through_inclusive'] or DT(signals['through_inclusive']) != until)):
        raise ValueError('SHARED_SIGNAL_PROVENANCE')
    times = _calendar(data['days'])
    if until is not None:
        times = [pair for pair in times if pair[0] <= until]
        if not times or times[-1][0] != until:
            raise ValueError('SHARED_INVALID_PREFIX')
    settings, releases = _settings(data)
    stream = SharedStream(settings)
    by_end = {DT(b['at']): b for b in signals['batches']}
    if len(by_end) != len(signals['batches']) or len(times) != len(data['minutes']):
        raise ValueError('SHARED_INPUT_CLOCK')
    for (at, expected), record in zip(times, data['minutes'], strict=True):
        batch = _market(record, at, expected)
        events = _batch_signals(by_end.pop(at, None), expected, at)
        stream.consume(at, batch, events, releases.pop(at, {}))
    if releases or by_end or until is None and stream.jm_count != len(stream.calendar):
        raise ValueError('SHARED_UNCONSUMED_SOURCE')
    return stream


def compare_single(stream):
    """Compare only like-for-like business fields, retaining separate run identities."""
    old = json.loads(joint.clock.inputs.old.read(joint.OUTPUT / 'training-base.json', SINGLE))
    fields = ('action', 'contract', 'side', 'quantity', 'price', 'gross', 'fee', 'fee_kind',
              'bar_end', 'fill_at', 'trading_day', 'bar_source', 'execution_source', 'fee_source')

    def select(rows, keys):
        return [{k: row[k] for k in keys} for row in rows]

    start = stream.windows[DAY(DAYS[0])][0].start
    previous = [r for r in old['fills'] if r['trading_day'] in DAYS]
    current = c._wire([asdict(f) for f in stream.account.fills])
    first = [r for r in old['candidates'] if r['day'] in DAYS]
    decisions = ('bar_end', 'day', 'signal', 'period', 'quantity_before', 'applied', 'actual', 'previous')
    protection = [r for r in old['holding_trace'] if DT(r['bar_end']) > start]
    behavior = ('bar_end', 'frequency', 'close', 'ema21', 'previous_low', 'quantity', 'status', 'reasons')
    if (not first or not previous or old['run'] == stream.account.run_id
            or select(previous, fields) != select(current, fields)
            or select(first, decisions) != select(c._wire(stream.candidates), decisions)
            or select(protection, behavior) != select(c._wire(stream.trace), behavior)):
        raise ValueError('SHARED_SINGLE_PRODUCT_DIVERGENCE')
    return dict(reference_sha256=SINGLE, reference_run=old['run'], matching_fills=len(current),
                matching_candidates=len(first), matching_position_steps=len(protection), compared_fill_fields=fields)


def _probe():
    from scripts.research import subing_original_shared_signals as scans

    data = json.load(sys.stdin)
    until = DT(data['minutes'][-1]['value']['rows'][0]['received_at'])
    result = scans.replay(data, until=until)
    stream = run(data, result, until=until)
    print(json.dumps([payload_hash(result['batches']), stream.fingerprint()]))


def check_prefixes(data, signals, stream):
    """Start each process with a physical prefix. It receives no prior actions, orders or fills."""
    from scripts.research import subing_original_shared_signals as scans

    points = {}
    for count, at, digest in stream.first.values():
        if count >= stream.count or count in points:
            continue
        cut = scans.prefix(data, at)
        expected = [b for b in signals['batches'] if DT(b['at']) <= at]
        if len(cut['minutes']) != count or any(
                c.end(row) > at for market in cut['rows'].values() for bars in market.values() for row in bars):
            raise ValueError('SHARED_CUTOFF_DRIFT')
        worker = subprocess.run([sys.executable, '-B', '-m', MODULE, '--probe'], cwd=joint.ROOT,
                                input=json.dumps(cut, allow_nan=False).encode(), stdout=subprocess.PIPE, check=True)
        if json.loads(worker.stdout) != [payload_hash(expected), digest]:
            raise ValueError(f'SHARED_PREFIX_DRIFT {count}')
        points[count] = dict(through=at, signals=payload_hash(expected), state=digest)
    return points


def _persist(account, target):
    if target.exists():
        descriptor = json.loads((target / 'journal.json').read_bytes())
        if (descriptor['identity']['run_id'] != account.run_id
                or descriptor['final_projection'] != c.journal.digest(c.journal.projection(account))):
            raise ValueError('SHARED_ACCOUNT_ARCHIVE_DRIFT')
    else:
        target.mkdir(parents=True)
        descriptor = c.journal.persist(account, target)
        c.blind.publish(target / 'journal.json', c.blind.encoded(descriptor))
    c.journal.restore(descriptor, target)
    return descriptor


def replay(*, publish=False):
    from scripts.research import subing_original_shared_inputs as inputs
    from scripts.research import subing_original_shared_signals as scans
    from scripts.research import subing_original_shared_reconcile as receipts

    data = inputs.load()
    signals = scans.replay(data)
    stream = run(data, signals)
    audit = receipts.reconcile(stream.account, data, stream.candidates, signal_payload=signals)
    comparison = compare_single(stream)
    cuts = check_prefixes(data, signals, stream)
    with tempfile.TemporaryDirectory() as temp:
        descriptor = _persist(stream.account, Path(temp) / 'ledger')
        if publish and _persist(stream.account, OUTPUT / 'ledger') != descriptor:
            raise ValueError('SHARED_LEDGER_FILE_IDENTITY')
    account = stream.account
    result = _wire(dict(
        scope='OPENED_HISTORICAL_SIMULATION_NO_OWNER_ORDERS', policy=RUN_ID, protocol_sha256=PROTOCOL,
        market_sha256=inputs.MARKET_SHA, classifications_sha256=payload_hash(signals), model_sha256=c.MODEL_SHA,
        signal_summary=signals['summary'], gaps=data['gaps'], clock_count=stream.count,
        product_count=len(account.policy.products), products=account.policy.products,
        risk_assumptions=asdict(account.policy), owner_risk_unproved=joint.UNKNOWN, research_lots=c.blind.OPEN_LOTS,
        admission_probe_points=c.blind.RISK_PROBE, executable_owner_orders=False, blind_score=None,
        clocks=stream.clocks, model_open_reviews=stream.candidates, period_evidence=stream.periods,
        position_steps=stream.trace, checkpoints=stream.first, verified_prefixes=cuts, final=stream.fingerprint(),
        position_comparison=comparison, account=c.journal.projection(account), ledger=descriptor,
        fills_by_contract=Counter(fill.contract for fill in account.fills),
        order_bounds={p: [day['order_bounds'] for day in data['days'][p]] for p in TRADING_PRODUCTS},
        independent_reconciliation=audit,
    ))
    if publish:
        raw = c.blind.encoded(result)
        path = OUTPUT / 'report.json'
        if not path.exists():
            c.blind.publish(path, raw)
        if path.read_bytes() != raw:
            raise ValueError('SHARED_REPLAY_ARTIFACT_DRIFT')
    return result


if __name__ == '__main__':
    if sys.argv[1:] == ['--probe']:
        _probe()
    elif not sys.argv[1:]:
        report = replay(publish=True)
        print(sha256(c.blind.encoded(report)).hexdigest(), report['position_comparison'], len(report['verified_prefixes']))
    else:
        raise SystemExit('unexpected shared replay argument')
