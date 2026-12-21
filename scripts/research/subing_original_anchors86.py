"""Seal verified, non-blind geometry calibration without backdating its activation."""

import argparse
from bisect import bisect_left
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256
import json
import re

from app.market_data.research_inputs import _wire
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original_entry27 import ShortFacts, _visible
from guiyi_quant.subing_original_entry28 import GeometryAnchor, _CONTRACTS
from guiyi_quant.subing_original_entry30 import ReviewedGeometry
from scripts.research import subing_adaptive_local85 as cohort
from scripts.research import subing_original_entry24 as review07
from scripts.research import subing_original_entry_study as older
from scripts.research import subing_original_owner27 as owner27
from scripts.research import subing_original_owner30 as owner30
from scripts.research import subing_original_owner31 as owner31


ROOT = cohort.ROOT
OUTPUT = ROOT / 'output/subing-original-86/anchors'
PLAN = 'a3a13b05667349075f28aff01d702ce8909c618b32daa3801822b24e9d7471cb'
COHORT = 'b74beb3b0766058eaed237736df324be02d4003c3055ce6fab6dc10c1f6f2da8'
POLICY = 'subing_original_86_reviewed_geometry_anchors_v1'
SHEETS = {
    '01': ('29238d4138f7d81d39dc8389636533552ed9269df0bdb93a43b68b37b5a1eb3b', ('A3', 'A4', 'A5')),
    '02': (older.REVIEW02_ANSWERS, ('A7a', 'A7b', 'A8', 'A9')),
    '03': (older.REVIEW03_ANSWERS, ('A13a', 'A13b', 'A14', 'C3-A', 'C3-B', 'C4-A', 'C4-B', 'C5-A', 'C5-B')),
}
EARLY = ('A1', 'A2', 'ZERO-A', 'ZERO-B')
J_CASES = ('J1', 'J2', 'J3')
APPROVED = frozenset((*EARLY, *J_CASES, 'L1', 'A28', 'A29', 'A30', 'A31', 'A33', 'A34',
                      *(case for _, cases in SHEETS.values() for case in cases)))
EXCLUDED = {
    **{f'V{n:02}': 'VALIDATION_ONLY_V' for n in range(1, 7)},
    **{f'U{n:02}': 'INDEPENDENT_SHORT_REVIEW_10' for n in range(1, 7)},
    **{f'K{n:02}': 'INDEPENDENT_SHORT_REVIEW_05' for n in range(1, 9)},
    'A12a': 'BLIND_BATCH5', 'A12b': 'BLIND_BATCH6', 'A12c': 'BLIND_BATCH6',
    'MAR02': 'INDEPENDENT_FULL_REPLAY',
}
CLOCKS = ('bar_end', 'confirmed_at', 'previous_end', 'previous_confirmed_at')
NUMERICS = ('height', 'close', 'local_ema', 'previous_local_ema', 'volume', 'previous_volume')


def require(condition, reason):
    if not condition:
        raise ValueError('ANCHORS86_' + reason)


def at(value):
    result = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    require(result.utcoffset() is not None, 'AWARE_CLOCK')
    return result.astimezone(timezone.utc)


def checked(path, digest):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == digest, 'HASH_' + path.name)
    return raw


def check_plan():
    raw = (ROOT / 'docs/research/subing-original-anchors86.md').read_bytes()
    protocol, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(protocol).hexdigest() == PLAN, 'PLAN')


def witness(path, digest, pointer, answer, recorded=None):
    return dict(path=str(path.relative_to(ROOT)), sha256=digest, pointer=pointer,
                answer=answer, historical_recorded_at=at(recorded) if recorded else None)


def answers():
    result = {}
    path = ROOT / 'docs/research/subing-original-owner-calibration.md'
    prior = path.read_bytes().partition('## 2026-12-12 批注 02'.encode())[0]
    require(sha256(prior).hexdigest() == older.EARLIER_OWNER_PREFIX_SHA, 'EARLY_APPROVAL')
    lines = prior.decode().splitlines()
    for name in EARLY:
        prefix = ('入场校准 '+name+'（' if name.startswith('A')
                  else '| ['+name[-1]+' · 202' )
        line, = (line for line in lines if line.startswith(prefix) and
                 (name.startswith('A') or '/zero-' + name[-1].lower() + '.png' in line))
        label = 'FAR' if name == 'A1' else 'NEAR'
        require(('不算零轴附近' if label == 'FAR' else '近零金叉' if name.startswith('ZERO') else '算零轴附近')
                in line, name+'_ANSWER')
        result[name] = label, witness(path, older.EARLIER_OWNER_PREFIX_SHA, name, line)
    for number, (digest, cases) in SHEETS.items():
        path = older.OWNER / f'owner-review-{number}.json'
        receipt = json.loads(checked(path, digest))
        require(receipt['mode'] == 'OWNER_APPROVED_AFTER_DRAFT' and receipt['original_blind_scoring'] is False,
                'DRAFT_APPROVAL')
        for name in cases:
            code = name.split('-')[0]
            if name in ('A7a', 'A7b', 'A13a', 'A13b'):
                code = name[:-1]
            item = receipt['answers'][code]
            answer = item['response']
            require(item['status'] == 'APPROVED' and answer, name+'_APPROVAL')
            label = 'FAR' if name in ('A7b', 'A13b', 'A14') or name.endswith('-B') else 'NEAR'
            require(('偏远' if label == 'FAR' else '近零') in answer, name+'_ANSWER')
            result[name] = label, witness(path, digest, 'answers/'+code, answer, receipt['recorded_at'])
    for number, owner, names in (('14', owner30, ('A28','A29','A30','A31')),
                                 ('15', owner31, ('A33','A34'))):
        approved = owner.report()
        for name in names:
            answer = approved['answers'][name]
            label = 'FAR' if name == 'A29' else 'NEAR'
            require(('偏远' if label == 'FAR' else '近零') in answer, name+'_ANSWER')
            path = older.OWNER / f'{owner.RULE_SHA}.txt'
            result[name] = label, witness(path, owner.RULE_SHA, number+'/'+name, answer, owner.RECORDED)
    path = older.OWNER / (review07.OWNER07_SHA + '.txt')
    digest = path.stem
    _, marker, text = checked(path, digest).decode().partition('苏冰 Original · 批注 07 · 历史校准 · 84bee196a2a8\n')
    require(marker, 'J_HISTORY_TITLE')
    for name in J_CASES:
        line, = (line for line in text.splitlines() if line.startswith(f'[{name}-交点 '))
        key, answer = line[1:].split('] ', 1)
        require(answer == '近零', name+'_ANSWER')
        result[name] = 'NEAR', witness(path, digest, key, answer)
    path = older.OWNER / (owner27.SHEETS['09'][3]+'.txt')
    answer = owner27._calibration('09')['L1']
    require(answer.startswith('近零｜'), 'L1_ANSWER')
    result['L1'] = 'NEAR', witness(path, path.stem, '09/L1', answer)
    require(set(result) == APPROVED, 'ANSWER_SCOPE')
    return result


def physical(key, row, prior, current):
    product, contract, frequency, day, stamp, side = key
    decision = row['decision']
    require(product in _CONTRACTS and _CONTRACTS[product].fullmatch(contract) and day <= '2026-03-31'
            and frequency in ('15m','30m','60m') and side in ('LONG','SHORT'), 'PHYSICAL_IDENTITY')
    require(prior['epoch'] == current['epoch'] and all(
        member['completed'] is True and member['quality'] == 'VERIFIED' and
        all(member[k] is not None for k in ('dif','dea','ema','close','volume')) for member in (prior, current)),
        'COMPLETE_PAIR')
    require((at(current['bar_end']), current['trading_day'], current['source'], at(current['confirmed_at']),
             prior['source']) == (at(stamp), day, row['source'], at(decision['known_at']), decision['previous_source']),
            'FROZEN_ENDPOINT')
    crossing = cross_point((prior['dif'], prior['dea']), current['dif'], current['dea'])
    require(crossing.cross == ('GOLDEN' if side == 'LONG' else 'DEATH') and
            D(str(crossing.height)) == D(decision['height']), 'RECOMPUTED_CROSS')
    market = ShortFacts(product, contract, frequency, date.fromisoformat(day), at(stamp), at(current['confirmed_at']),
                        at(prior['bar_end']), at(prior['confirmed_at']), current['source'], prior['source'],
                        D(str(crossing.height)), D(current['close']), D(current['ema']), D(prior['ema']),
                        'UNPROVEN', D(current['volume']), D(prior['volume']))
    require(_visible(market, market.confirmed_at) and market.height != 0, 'MARKET_CLOCK')
    return market


def build():
    check_plan()
    saved = cohort.archive.anchor67.read(cohort.OUTPUT, COHORT)
    require(saved['protocol'] == cohort.PLAN and len(saved['rows']) == 54, 'COHORT')
    selected, excluded, seen = [], [], set()
    for source in saved['rows']:
        names = tuple(source['case_ids'])
        require(len(names) == 1 and names[0] not in seen, 'UNIQUE_CASE')
        name = names[0]
        seen.add(name)
        if name in EXCLUDED:
            excluded.append(dict(case=name, reason=EXCLUDED[name]))
        else:
            require(name in APPROVED, 'UNKNOWN_HISTORY_ROLE')
            selected.append((name, tuple(source['key']), source))
    require(seen == APPROVED | EXCLUDED.keys(), 'CASE_SCOPE')
    catalog = cohort.rank59.transfer._features_catalog([key for _, key, _ in selected])
    manuals = answers()
    projection36 = cohort.rank59.transfer.previous
    prior_path, prior_sha = projection36.SOURCES[36]
    prior_cases = projection36._read(prior_path, prior_sha)['cases']
    c_cases = older._checked(older.OWNER/'03/replay.json', older.REVIEW03_REPLAY_SHA)['profiles']['cases']
    cache, rows = {}, []
    for name, key, source in selected:
        label, answer = manuals[name]
        require(label == source['human'], name+'_APPROVAL_DRIFT')
        _, contract, frequency, _, stamp, side = key
        identity = (*key[:3], source['market'])
        if identity not in cache:
            matches = [bars for pin,bars in catalog[key[:3]] if pin == source['market']]
            if not matches:
                excluded.append(dict(case=name, reason='PHYSICAL_SOURCE_UNAVAILABLE'))
                continue
            bars, = matches
            cache[identity] = bars, tuple(at(r['bar_end']) for r in bars)
        bars, ends = cache[identity]
        index = bisect_left(ends, at(stamp))
        if not 0 < index < len(ends) or ends[index] != at(stamp):
            excluded.append(dict(case=name, reason='COMPLETED_PAIR_UNAVAILABLE'))
            continue
        market = physical(key, source, *bars[index-1:index+1])
        if name in prior_cases:
            original = prior_cases[name]
            old = original['market']
            require((old['product'], old['contract'], old['frequency'], old['trading_day'], at(old['bar_end']),
                     D(old['close']), original['human_geometry']) == (*key[:4], market.bar_end, market.close, label)
                    and D(old['height']).quantize(D('.000001')) == market.height.quantize(D('.000001')),
                    name+'_ASSESSMENT36')
        if name.split('-')[0] in c_cases:
            code, panel = name.split('-')
            original = c_cases[code]['panels'][panel]
            old = original['facts']
            require((old['scope']['product'], old['contract'], old['scope']['frequency'], old['scope']['side'],
                     at(old['bar_end']), D(old['close']), original['intersection_label']) ==
                    (market.product, contract, frequency, side, market.bar_end, market.close, label)
                    and D(old['height_points']) == market.height, name+'_C_PANEL')
        rows.append(dict(case=name, geometry=label, side=side, market=asdict(market),
                         market_sha256=source['market'], answer=answer, point_distance=abs(market.height),
                         relative_distance=str(Fraction(abs(market.height))/Fraction(market.close))))
    return dict(protocol=PLAN, policy=POLICY, cohort=COHORT, rows=rows, exclusions=excluded)


def _encode(payload):
    return (json.dumps(_wire(payload), ensure_ascii=False, sort_keys=True, separators=(',', ':'))+'\n').encode()


def _market(data):
    return ShortFacts(**(data | {name: at(data[name]) for name in CLOCKS}
                         | {name: D(data[name]) for name in NUMERICS}
                         | dict(trading_day=date.fromisoformat(data['trading_day']))))


def _reviewed(payload):
    require((payload['protocol'], payload['policy'], payload['cohort']) == (PLAN, POLICY, COHORT), 'SCHEMA')
    known_by = at(payload['activation_at'])
    cases, keys, result = set(), set(), []
    for row in payload['rows']:
        market = _market(row['market'])
        answer = row['answer']
        key = (market.product, market.contract, market.frequency, market.bar_end)
        case = row['case']
        require(case in APPROVED and case not in cases and key not in keys, 'DUPLICATE_OR_UNAPPROVED')
        require(_visible(market, known_by) and market.height != 0 and row['geometry'] in ('NEAR','FAR')
                and row['side'] in ('LONG','SHORT') and answer['answer'].strip()
                and market.trading_day <= date(2026,3,31), 'REVIEWED_FACTS')
        require(abs(market.height) == D(row['point_distance']) and
                Fraction(row['relative_distance']) == Fraction(abs(market.height))/Fraction(market.close), 'DISTANCE')
        if answer['historical_recorded_at'] is not None:
            require(market.confirmed_at <= at(answer['historical_recorded_at']) <= known_by, 'ANSWER_CLOCK')
        require(all(re.fullmatch('[0-9a-f]{64}', value) for value in
                    (answer['sha256'], row['market_sha256'], market.source, market.previous_source)), 'WITNESS_DIGEST')
        cases.add(case)
        keys.add(key)
        result.append(ReviewedGeometry(GeometryAnchor(case, market, row['side'], row['geometry']),
                                       known_by, answer['sha256']+':'+answer['pointer']))
    excluded = payload['exclusions']
    exclusions = {row['case']:row['reason'] for row in excluded}
    require(cases.isdisjoint(exclusions) and cases | exclusions.keys() == APPROVED | EXCLUDED.keys()
            and len(excluded) == len(exclusions) and all(exclusions.get(k) == v for k,v in EXCLUDED.items()),
            'SEALED_SCOPE')
    return tuple(result)


def read(pin, *, output=OUTPUT):
    require(isinstance(pin,str) and re.fullmatch('[0-9a-f]{64}', pin), 'PIN')
    return json.loads(checked(output / (pin+'.json'), pin))


def load(pin, *, output=OUTPUT) -> tuple[ReviewedGeometry, ...]:
    """Verify the sealed identity and restore typed anchors without reopening sources."""
    return _reviewed(read(pin, output=output))


def available(pin, *, as_of, output=OUTPUT) -> tuple[ReviewedGeometry, ...]:
    cutoff = at(as_of)
    return tuple(anchor for anchor in load(pin, output=output) if anchor.known_by <= cutoff)


def seal(*, output=OUTPUT):
    payload = build()
    payload['activation_at'] = datetime.now(timezone.utc)
    raw = _encode(payload)
    _reviewed(json.loads(raw))
    pin = sha256(raw).hexdigest()
    output.mkdir(parents=True, exist_ok=True)
    target = output / (pin+'.json')
    with target.open('xb') as stream:
        stream.write(raw)
    return pin


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify')
    args = parser.parse_args()
    pin = args.verify or seal()
    loaded = load(pin)
    print(json.dumps(dict(pin=pin, active_from=loaded[0].known_by.isoformat(), admitted=len(loaded)),
                     ensure_ascii=False))
