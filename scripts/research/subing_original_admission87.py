"""Rebuild JM15 Original admission at each completed physical cross."""

from collections import Counter
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_original_chain71 as chain
from scripts.research import subing_original_distance86 as distance
from scripts.research import subing_original_gate71 as entry_input
from scripts.research import subing_original_opening86 as opening


PLAN = '40a1a776bdbf52ae6da61a4d61dcdc4422bff5312fe1a219424ff14793330d66'
POLICY = 'subing_original87_jm15_point_in_time_admission_v1'
LIBRARY = distance.LIBRARY
TAPE = entry_input.e.Tape
SCOPE = opening.old.opening.SCOPE
AT, DAY = opening.AT, opening.DAY
ACTIONS = {'DO_NOT_OPEN': 726, 'WAIT_EVIDENCE': 653}


def require(condition, reason):
    if not condition:
        raise ValueError('ADMISSION87_' + reason)


def check_plan():
    raw = (chain.ROOT / 'docs/research/subing-original-admission87.md').read_bytes()
    head, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(head).hexdigest() == PLAN, 'PLAN')


def _calendar(execution):
    windows = {}
    for item in execution.calendar:
        require(item.sessions, 'EMPTY_SESSION')
        day = item.sessions[0].trading_day
        if execution.rank1_by_day.get(day) != item.contract:
            continue
        key = item.contract, day
        require(key not in windows and all(
            session.trading_day == day and session.known_at <= session.start < session.end
            and session.source_identity for session in item.sessions), 'SESSION_PROVENANCE')
        windows[key] = item.sessions
    require({day for _, day in windows} == execution.rank1_by_day.keys(), 'SESSION_DAYS')
    return windows


def _signal(tape, cross, sessions, library):
    at, known = AT(cross['bar_end']), AT(cross['confirmed_at'])
    require((tape.product, tape.contract, cross['product'], cross['frequency']) ==
            ('jm', cross['physical_contract'], 'jm', '15m') and known == at + opening.TICK,
            'SCOPE_OR_COMPLETION')
    pair = tape.pair('15m', at)
    require(pair is not None and all(row['factor_ready'] for row in pair), 'CURRENT_PAIR')
    previous, current = pair
    point = cross_point((float(previous['dif']), float(previous['dea'])), float(current['dif']), float(current['dea']))
    require(point.cross in ('GOLDEN', 'DEATH')
            and cross['direction'] == ('LONG' if point.cross == 'GOLDEN' else 'SHORT')
            and D(cross['height']) == D(str(point.height))
            and all(cross[k] == current[k] for k in ('close', 'volume', 'ema', 'ema_slope'))
            and D(current['ema']) - D(previous['ema']) == D(current['ema_slope']), 'CROSS_FACTORS')

    facts, adjacent, range_finding, upper = entry_input.inputs(tape, cross)
    discipline = opening.review(tape, cross, sessions)
    require((discipline['contract'], discipline['day'], discipline['at'], discipline['known_at']) ==
            (tape.contract, cross['trading_day'], at, known)
            and (discipline['reason'], discipline['first_exit']) ==
            (range_finding.reason, range_finding.first_exit_at)
            and discipline['state'] != 'MARKET_PREFIX_UNPROVEN', 'OPENING_PREFIX')
    if 'last_source' in discipline:
        require((discipline['last_source'], discipline['last_known'], discipline['close']) ==
                (facts.market.source, known, facts.market.close)
                and discipline['opening_known'] <= known
                and (discipline['first_exit_known'] is None or discipline['first_exit_known'] <= known),
                'OPENING_VISIBILITY')
    projection = distance.observation(facts, adjacent, range_finding, library, as_of=known)
    require((projection['mode'], projection['source'], projection['contract'], projection['at'],
             projection['known_at'], projection['side'], projection['range_reason'], projection['intent']) ==
            (distance.LIVE, current['source'], tape.contract, at, known, facts.side, discipline['reason'], None),
            'POINT_IN_TIME_BINDING')
    return facts, upper, discipline, projection


def _row(proof):
    facts, upper, opening_facts, projection = proof
    market = facts.market
    slopes = tuple(p.slope for p in facts.prior)
    higher = [(p.bar.frequency, p.bar.bar_end, p.slope, p.close_minus_average) for p in facts.prior]
    gap = projection['reason']
    if gap == 'A24_SIGNED_GEOMETRY_UNPROVEN':
        gap = 'D3' if opening_facts['reason'] == opening.P17 else 'D3_AND_OPENING'
    aligned = market.slope * (1 if facts.side == 'LONG' else -1) > 0
    action = projection['action']
    require(not action.startswith('OPEN_') or (action == 'OPEN_' + facts.side and aligned
            and opening_facts['reason'] == opening.P17 and projection['geometry'] == 'NEAR'), 'QUALIFICATION')
    return dict(at=market.bar_end, confirmed_at=market.confirmed_at, product=market.product,
                contract=market.contract, frequency=market.frequency, day=str(market.trading_day),
                side=facts.side, source=market.source, previous_source=market.previous_source,
                height=market.height, close=market.close, ema=market.local_ema, slope=market.slope,
                volume=market.volume, previous_volume=market.previous_volume, aligned=aligned,
                geometry=projection['geometry'], higher=higher, upper_evidence=upper,
                opposite=slopes[0]*slopes[1] < 0 if len(slopes) == 2 else None,
                range_reason=opening_facts['reason'], range_exit=opening_facts['first_exit'],
                reason=projection['reason'], gap=gap, before_range=projection['before_range'],
                action=action, intent=None,
                evidence=chain.digest((POLICY, PLAN, LIBRARY, asdict(market), upper, opening_facts, projection)))


def build(prepared) -> dict[datetime, dict]:
    """Return the authenticated, strictly time-ordered actual-volume decision rows."""
    check_plan()
    execution, physical, seam = prepared
    expected = SCOPE._coverage(prepared)
    require(chain.digest({key: part.identity for key, part in physical.items()}) == SCOPE.PHYSICAL, 'ARCHIVES')
    sessions = _calendar(execution)
    library = distance.load_library(LIBRARY)
    rows, sources = {}, set()
    for contract, part in physical.items():
        SCOPE._rows(part, contract, expected)
        tape = TAPE(part.item)
        published = {AT(cross['bar_end']): cross for cross in part.item['crossings']['15m']}
        for at, current, _ in SCOPE._targets(part):
            cross = published[at]
            day = DAY(current['trading_day'])
            known = AT(cross['confirmed_at'])
            require(at not in rows and current['source'] not in sources
                    and execution.rank1_by_day[day] == contract
                    and all(known < review.known_by for review in library), 'IDENTITY_OR_ACTIVATION')
            calendar = sessions[contract, day]
            proof = _signal(tape, cross, calendar, library)
            prefix = entry_input.cropped(tape, cross)
            require(proof == _signal(prefix, cross, calendar, library), 'PREFIX_INVARIANCE')
            require(proof[-1]['donors'] == 0, 'HISTORICAL_DONOR')
            rows[at] = _row(proof)
            sources.add(current['source'])
    require(len(rows) == 1379 and sum(at < seam for at in rows) == 573
            and Counter(row['action'] for row in rows.values()) == ACTIONS, 'FROZEN_SCOPE')
    return dict(sorted(rows.items()))


def summary(rows):
    """A reproducible identity for the ordered admission evidence."""
    require(list(rows) == sorted(rows) and all(at == row['at'] for at, row in rows.items()), 'ORDER')
    return dict(policy=POLICY, plan=PLAN, library=LIBRARY, n=len(rows),
                actions=dict(sorted(Counter(row['action'] for row in rows.values()).items())),
                evidence=chain.digest(list(rows.values())))
