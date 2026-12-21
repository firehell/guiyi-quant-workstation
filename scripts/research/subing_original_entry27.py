"""Compare answered historical shorts and 11 captions without changing the old papers."""

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import json

from app.market_data.aggregation import SessionWindow, bucket_window_for_bar, expected_intraday_ends
from guiyi_quant import subing_original_entry27 as rules
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original.exits import ExitState
from guiyi_quant.subing_original.holding import HoldingPeriod
from guiyi_quant.subing_original_priority14 import EndpointFinalization, PriorityCursor, observation
from scripts.research import subing_original_blind_score18 as score
from scripts.research import subing_original_entry23 as previous
from scripts.research import subing_original_entry24 as longs
from scripts.research import subing_original_five21 as jm_sessions
from scripts.research import subing_original_owner18 as owner05
from scripts.research import subing_original_owner23 as owner10
from scripts.research import subing_original_period16 as history
from scripts.research import subing_original_short22 as hourly


ROOT = previous.comparison.ROOT
OWNER09 = '85336ee4453a4646274b222e9b1a6b690b55f47baa793782f00e1c303a7d2b5b'
OWNER10 = 'ef25ede081dac896f43ae0b27be71865c049da3b52725b83f8d99fb8c47376ea'
OWNER11 = 'da92d8d9bfe9f83eff43b848cc4bd6c7e20349ead45ce0445b6a5343c23e57ba'
HOURLY_SHA = '973c30678db5460e58666e5f7de687e1fd95bb79dabffb75850364ccbced3de6'
OUT = ROOT / 'output/subing-original-evidence-27/entry'
SA_PROOF = OUT / 'sa-sessions.json'
SA_SHA = 'ca594333ef3ec79657f68901cdffd9eaccbdb850d4ba7a91aff7be54d0622c01'
U01_PROOF = OUT / 'u01-sessions.json'
U01_SHA = '49e3019c0d2b637f6f37258db54abe720fd8386118878c0846b73bbb17856aca'
BASELINE_REPORT_SHA = 'd97713bc37e67594ea5d3b5cb0a1d0ce1de4e4fa07c5ac08f19e66ae44662b46'
DT = datetime.fromisoformat


def _direction(close, ema, prior):
    if None in (close, ema, prior):
        return 'UNPROVEN'
    return ('BELOW' if close < ema else 'ABOVE' if close > ema else 'AT') + (
        '_FALLING' if ema < prior else '_RISING' if ema > prior else '_FLAT')


def _jm_clock():
    data = jm_sessions.load()
    days = {day: segment['contract'] for segment in data['segments'] for day in segment['days']}
    calendar = {day: tuple(SessionWindow(DT(start), DT(end)) for start, end in sessions)
                for day, sessions in data['sessions'].items()}
    return days, calendar


def _duration(market, *, product, contract, frequency, current, previous):
    days, sessions, exact = market
    evidence = []
    for day, at in (previous, current):
        key = product, contract, frequency, str(day), at
        if key in exact:
            authorized = exact[key]
        elif product == 'jm' and days.get(str(day)) == contract:
            authorized = sessions[str(day)]
        else:
            return None
        windows = [w for w in authorized if w.start < at <= w.end]
        if len(windows) != 1:
            raise ValueError('ENTRY27_SESSION_ENDPOINT')
        window, = windows
        bucket = bucket_window_for_bar(window, frequency, at)
        if bucket.end != at:
            raise ValueError('ENTRY27_UNCOMPLETED_BUCKET')
        evidence.append((int((at - bucket.start).total_seconds()) // 60, window.start))
    (before, a), (now, b) = evidence
    return before, now, a != b


def _common(event, market):
    o, parsed = previous._facts(event)
    a, b = event['context'][-2:]
    upper = event['higher']['1d']
    daily = _direction(o.daily.close, o.daily.ema21, previous.comparison.numeric(upper[-2], 'ema21')) if (
        o.daily is not None and len(upper) >= 2) else 'UNPROVEN'
    spans = _duration(market, product=o.product, contract=o.contract, frequency=o.frequency,
                      previous=(a['trading_day'], o.previous_bar_end), current=(b['trading_day'], o.bar_end))
    facts = rules.ShortFacts(o.product, o.contract, o.frequency, o.trading_day, o.bar_end, o.confirmed_at,
                             o.previous_bar_end, o.previous_confirmed_at, o.source_identity, o.previous_source_identity,
                             D(parsed['height']), o.close, o.ema21, previous.comparison.numeric(a, 'ema21'), daily,
                             o.volume, o.previous_volume, spans)
    return facts, parsed['input_sha256']


def _old_answers(events):
    comp = previous.comparison
    comp.original_anchors(events)
    archive = json.loads(comp.checked('output/subing-original-owner-review/03/replay.json', comp.REVIEW))
    rows = []
    for code in ('C3', 'C4', 'C5'):
        for letter, panel in archive['profiles']['cases'][code]['panels'].items():
            given = {'actual': 'OBSERVE', 'equal': 'OPEN_SHORT'} if (code, letter) == ('C3', 'A') else (
                {'equal': 'DO_NOT_OPEN'} if (code, letter) == ('C3', 'B') else {})
            rows.append((f'{code}-{letter}', events[panel['facts']['signal_source']], panel['intersection_label'], {}, given))
    raw = comp.checked(f'output/subing-original-owner-review/{previous.OWNER}.txt', previous.OWNER).decode()
    choices = [owner05._short_choice(*line[1:].split('] ', 1)) for line in raw.splitlines()
               if line.startswith('[K') and line[1:4] in score.K_IDS]
    receipt, = (receipt for receipt in owner05.RECEIPTS if receipt.digest == previous.OWNER)
    digest, _, market = comp.verify()
    report = score._score05(choices, lock_prefix=digest[:12], received_at=receipt.recorded_at)
    if tuple(item['id'] for item in choices) != score.K_IDS or report['disposition'] != 'COMPLETE':
        raise ValueError('ENTRY27_LEGACY_K_IDENTITY')
    for choice, event in zip(choices, market, strict=True):
        rows.append((choice['id'], event, previous.GEOMETRY[choice['near']],
                     {lane: previous.ACTIONS[choice[lane]] for lane in rules.SCENARIOS}, {}))
    return rows


def _paper10(events, approved):
    board = owner10.board
    frozen = json.loads(score._pinned(board.OUT / 'private/answers.json', owner10.SEAL))
    rows = []
    if set(frozen['data']['records']) != {f'U{i:02d}' for i in range(1, 7)}:
        raise ValueError('ENTRY27_NEW_U_IDENTITY')
    for key, row in frozen['data']['records'].items():
        event = events[row['event']]
        if previous.comparison.digest(previous.comparison.encoded(event)) != row['market_sha256']:
            raise ValueError('ENTRY27_U_MARKET_PREFIX')
        answer = owner05._short_choice(key, approved[key])
        if answer['seen']:
            raise ValueError('ENTRY27_U_NOT_INDEPENDENT')
        rows.append((key, event, previous.GEOMETRY[answer['near']],
                     {lane: previous.ACTIONS[answer[lane]] for lane in rules.SCENARIOS}, {}))
    return rows


def _session_targets(answered, *, product, code=None):
    return frozenset((event['contract'], event['frequency'], str(row['trading_day']), DT(row['bar_end']))
                     for label, event, *_ in answered if event['product'] == product and (code is None or label == code)
                     for row in event['context'][-2:])


def _session_proof(market, targets, *, product):
    output = []
    for contract, frequency, day, at in sorted(targets):
        day = date.fromisoformat(day)
        sessions = market.session_windows(symbol=product, trading_day=day)
        endpoints = market.expected_contract_replay_endpoints(symbol=product, contract=contract, frequency=frequency,
                                                               trading_day=day, since=day, cutoff=at)
        output.append(dict(contract=contract, frequency=frequency, day=day, cutoff=at,
                           sessions=[(w.start, w.end) for w in sessions if w.start < at], endpoints=endpoints))
    return output


def _parse_sessions(payload, targets, *, product):
    output = {}
    for item in payload:
        contract, frequency, day, at = item['contract'], item['frequency'], item['day'], DT(item['cutoff'])
        key = contract, frequency, day, at
        windows = tuple(SessionWindow(DT(start), DT(end)) for start, end in item['sessions'])
        observed = tuple((DT(end), trading_day) for end, trading_day in item['endpoints'])
        expected = tuple((end, day) for end in expected_intraday_ends(windows, frequency) if end <= at)
        if key in output or not observed or observed[-1] != (at, day) or observed != expected:
            raise ValueError('ENTRY27_ENDS_NOT_AUTHORITATIVE')
        output[key] = windows
    if targets != output.keys():
        raise ValueError('ENTRY27_SESSION_TARGET_SCOPE')
    return {(product, *key): windows for key, windows in output.items()}


def _parse_u01(payload, targets):
    if payload['product'] != 'jm' or payload['case'] != 'U01' or len(targets) != 2:
        raise ValueError('ENTRY27_U01_TARGET_SCOPE')
    exact = _parse_sessions(payload['records'], targets, product='jm')
    before, current = sorted(targets, key=lambda item: item[-1])
    current_record, = (item for item in payload['records'] if DT(item['cutoff']) == current[-1])
    if (before[:2] != current[:2] or before[2] >= current[2] or payload['calendar_predecessor'] != before[2]
            or DT(payload['prior_day_final_session_end']) != before[-1] or exact[('jm', *before)][-1].end != before[-1]
            or len(current_record['endpoints']) != 1):
        raise ValueError('ENTRY27_U01_ENDPOINTS_NOT_ADJACENT')
    return exact


def capture_sessions(scope):
    from scripts.research import subing_original_batch6 as writer
    from scripts.research import subing_original_full_blind_holding as h
    from scripts.research import subing_original_owner27 as intake

    answers = intake.report()['answers']
    events = previous.archive.load(expected_sha256=previous.comparison.ARCHIVE)['events']
    answered = (*_old_answers(events), *_paper10(events, answers))
    if scope == 'sa':
        product, artifact = 'sa', SA_PROOF
        targets = _session_targets(answered, product=product)
    elif scope == 'u01':
        product, artifact = 'jm', U01_PROOF
        targets = _session_targets(answered, product=product, code='U01')
    else:
        raise ValueError('ENTRY27_SESSION_SCOPE')
    with h.readonly_source(h.ARCHIVE) as source:
        records = _session_proof(source.market, targets, product=product)
        if scope == 'u01':
            before, current = sorted(targets, key=lambda item: item[-1])
            prior_day = date.fromisoformat(before[2])
            payload = dict(product=product, case='U01', records=records,
                           calendar_predecessor=source.market.previous_trading_day(product, date.fromisoformat(current[2])),
                           prior_day_final_session_end=source.market.session_windows(symbol=product, trading_day=prior_day)[-1].end)
        else:
            payload = records
        raw = previous.comparison.encoded(payload)
    if scope == 'u01':
        _parse_u01(json.loads(raw), targets)
    else:
        _parse_sessions(json.loads(raw), targets, product=product)
    artifact.parent.mkdir(parents=True, exist_ok=True)
    if not artifact.exists():
        writer.publish(artifact, raw)
    elif artifact.read_bytes() != raw:
        raise ValueError('ENTRY27_SESSION_ARTIFACT_CHANGED')
    return previous.comparison.digest(raw)


def _hourly(market, approved):
    pinned = json.loads(hourly.read(hourly.REPORT, HOURLY_SHA))
    rank, days, blocks = hourly._inputs()
    out = []
    for n, record in enumerate((row for row in pinned['records'] if row['verdict'] == 'OPEN_SHORT'), 1):
        code = f'L{n}'
        tag, action, *_ = approved[code].split('｜')
        at, contract, day = DT(record['end']), record['contract'], date.fromisoformat(record['day'])
        segment, owned = next((s, d) for s, c, d in hourly.prior._segments(rank) if c == contract and day in d)
        frames = hourly.prior._frames(blocks[contract, '60m'], owned, segment, hourly.MARKET_SHA, at)
        upper = hourly.prior._frames(blocks[contract, '1d'], owned, segment, hourly.MARKET_SHA, at)
        daily = {row.trading_day: row for row, _ in upper if row.known < at}
        large, earlier = daily.get(days[day]), daily.get(days[days[day]])
        a, b = tuple(row for row, _ in frames)[-2:]
        point = cross_point((a.dif, a.dea), b.dif, b.dea)
        height = D(str(point.height))
        if (point.cross != 'DEATH' or (a.end, b.end, height, b.close, a.volume, b.volume) != (
            DT(record['prior_end']), at, D(record['cross']), D(record['close']), D(record['previous_volume']), D(record['volume'])
        ) or large is None or earlier is None or large.end != DT(record['daily_at'])):
            raise ValueError('ENTRY27_L_MARKET_PREFIX')
        spans = _duration(market, product='jm', contract=contract, frequency='60m',
                          previous=(a.trading_day, a.end), current=(b.trading_day, b.end))
        ref = f'{hourly.MARKET_SHA}:{contract}:60m'
        facts = rules.ShortFacts('jm', contract, '60m', day, b.end, b.known, a.end, a.known,
                                 f'{ref}:{b.end.isoformat()}', f'{ref}:{a.end.isoformat()}', height, b.close,
                                 b.average, a.average, _direction(large.close, large.average, earlier.average),
                                 b.volume, a.volume, spans)
        out.append((rules.Anchor(code, facts, previous.GEOMETRY[tag], previous.ACTIONS[action], None),
                    dict(market=hourly.MARKET_SHA, old_selected_research_action=record['verdict'], given_actions={})))
    if len(out) != 3:
        raise ValueError('ENTRY27_L_CHART_COUNT')
    return out


def _shorts(approved):
    data = previous.archive.load(expected_sha256=previous.comparison.ARCHIVE)['events']
    answered = (*_old_answers(data), *_paper10(data, approved))
    pinned = previous.comparison.checked(str(SA_PROOF.relative_to(ROOT)), SA_SHA)
    exact = _parse_sessions(json.loads(pinned), _session_targets(answered, product='sa'), product='sa')
    pinned = previous.comparison.checked(str(U01_PROOF.relative_to(ROOT)), U01_SHA)
    exact.update(_parse_u01(json.loads(pinned), _session_targets(answered, product='jm', code='U01')))
    market = (*_jm_clock(), exact)
    prepared = []
    for key, event, label, actions, given in answered:
        facts, digest = _common(event, market)
        prepared.append((rules.Anchor(key, facts, label, actions.get('actual'), actions.get('equal')),
                         dict(market=digest, given_actions=given)))
    prepared += _hourly(market, approved)
    anchors = tuple(row for row, _ in prepared)
    keys = {(row.facts.contract, row.facts.frequency, row.facts.bar_end) for row in anchors}
    if len(anchors) != len(keys) or len(keys) != 23:
        raise ValueError('ENTRY27_PHYSICAL_SAMPLE_COUNT')
    counts, charts = Counter(), {}
    for row, provenance in prepared:
        facts = row.facts
        strict = rules.strict_short(facts, as_of=facts.confirmed_at)
        raw = {lane: rules.research_short(facts, anchors, as_of=facts.confirmed_at, lane=lane) for lane in rules.SCENARIOS}
        durations = {lane: rules.research_short(facts, anchors, as_of=facts.confirmed_at, lane=lane, match_duration=True)
                     for lane in rules.SCENARIOS}
        for mode, guesses in (('strict', {lane: strict for lane in rules.SCENARIOS}), ('raw', raw), ('duration_matched', durations)):
            for lane, result in guesses.items():
                answer = getattr(row, lane)
                if answer is not None:
                    verdict = 'abstain' if result.action == 'WAIT_EVIDENCE' else 'match' if result.action == answer else 'difference'
                    counts[f'{mode}:{lane}:{verdict}'] += 1
        charts[row.identity] = dict(facts=asdict(facts), slope=facts.slope, owner_geometry=row.geometry,
                                    owner_actual=row.actual, owner_equal=row.equal, strict=asdict(strict),
                                    raw={lane: asdict(value) for lane, value in raw.items()},
                                    duration_matched={lane: asdict(value) for lane, value in durations.items()}, **provenance)
    missing = [key for key, chart in charts.items() if chart['facts']['duration_pair'] is None]
    return dict(charts=charts, counts=counts, sa_session_proof_sha256=SA_SHA, u01_session_proof_sha256=U01_SHA,
                durations=dict(proven=len(charts) - len(missing), missing=missing), independent_score=None, intent=None)


def _period_cases():
    source, records, _, _ = next(history._jm2605())
    phase, managed = [], []
    for at, row in sorted(records.items()):
        ema = tuple(item[0] for item in row.values())
        crosses = tuple(item[1] for item in row.values() if item[1] is not None)
        if not crosses:
            continue
        facts = ema + crosses
        day = facts[0].trading_day
        known = max(item.fact.confirmed_at for item in facts)
        entry = facts[0].fact
        cursor = PriorityCursor(entry.product, entry.contract, source)
        receipt = EndpointFinalization(entry.product, entry.contract, source, at, day, known,
                                       f'{source}:{at.isoformat()}', tuple(map(observation, facts)))
        options = dict(incoming=facts, background=(), endpoint=at, as_of=known, trading_day=day,
                       expected_frequency=frozenset(row), prior_trading_day=None, finalization=receipt, segment=source)
        if len(crosses) > 1:
            flat = DecisionState(entry.product, entry.contract)
            reviewed, action = rules.review_period27(cursor, flat, **options)
            phase.append(dict(at=at, relation=reviewed.cross_relation, independent=reviewed.independent_relation, action=action))
        cross = crosses[0].fact
        side = 'LONG' if cross.side == 'SHORT' else 'SHORT'
        if side in {item['side'] for item in managed}:
            continue
        freq = cross.frequency
        before = at - timedelta(days=1)
        for quantity in (3, 1):
            state = DecisionState(entry.product, entry.contract, as_of=before, quantity=quantity,
                                  period=HoldingPeriod(freq, freq, before),
                                  exit_state=ExitState('ENTRY27_GIVEN_POSITION', entry.product, entry.contract, side, freq, before))
            _, action = rules.review_period27(cursor, state, **options)
            managed.append(dict(at=at, frequency=freq, side=side, quantity=quantity, action=action))
    return dict(raw_multi_period=phase, given_management_examples=managed, intent=None)


def replay():
    from scripts.research import subing_original_owner27 as intake

    record = intake.report()
    approved = record['answers']
    strict_a19 = longs.replay()
    return json.loads(previous.comparison.encoded(dict(policy=rules.POLICY, shorts=_shorts(approved),
                                                      supersedes_sha256=BASELINE_REPORT_SHA,
                                                      original_independent_u=record['independent'],
                                                      answer_sources=dict(**record['sources'], K=previous.OWNER,
                                                                          C=previous.comparison.REVIEW),
                                                      original_answers={'A19': approved['A19'], 'A20': approved['A20']},
                                                      a19=dict(charts=strict_a19['charts'], rule_transfer='VOLUME_SUFFICIENCY_UNPROVEN'),
                                                      a20=_period_cases(), independent_score=None, intent=None)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    capture = parser.add_mutually_exclusive_group()
    capture.add_argument('--capture-sa', action='store_const', dest='scope', const='sa')
    capture.add_argument('--capture-u01', action='store_const', dest='scope', const='u01')
    if (scope := parser.parse_args().scope) is not None:
        try:
            print(capture_sessions(scope))
        except Exception as error:
            raise SystemExit(f'ENTRY27_SESSION_MDS_READ_UNAVAILABLE:{type(error).__name__}') from None
    else:
        print(json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True))
