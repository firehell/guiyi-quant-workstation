"""Attribute frozen S2 handover gates to their source and compare the same prestate."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from scripts.research import subing_original_handover85 as handover

ROOT = handover.ROOT
OUTPUT = ROOT / 'output/subing-original-86/basis'
PROTOCOL = '0872e30a7c5d8ef2a164d377749059b810090ea5223040e84f580d2c85471fe9'
SOURCE = 'f5de96ada3f36bff7553bad83c0bedf2ccd6d2d863904a8e9a23ba6b10b2a02b'
MARCH = 'a061a56f4409da3e212f77faeb3253a1b4d3ed6bfcc8914efc910ddeccb1ef14'
SA = '903e16d26da1e3ef19d03bdbe1acbd415979f4b142aba44ea177282f1699ec36'
COURSES = Path('/Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/courses')
LESSONS = (
    ('005', 'c850d701e4f39b6f1e9cb53228f4948f23fe811357aec37d98053bf19cb73ecc',
     ('假设我这个时候开了仓哈', '这不就把15分钟的单子拿到30分钟了，再看一小时',
      '你亏损的单子你可以减减仓，但是盈利的单子一定要拿下去')),
    ('010', '5945732d2cd5b3def9022b835153f39d81afd1e8c855f2dac9f0aa3f1137cdf1',
     ('其实我只要盈利之后啊', '我就把盈利放到下一个周期去看了')),
    ('013', '10989887898c8d72e729105327cd27509aa9da5e74070f87e4b8c27a431f99e6',
     ('我们把盈利单子放到大周期之后，依然符合。大周期的这个呃持仓条件',)),
)
AT = handover.AT


def require(ok, reason):
    if not ok:
        raise ValueError('BASIS86_' + reason)


def checked(path, identity):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == identity, 'SOURCE_DIGEST')
    return raw


def source_evidence():
    lessons = {}
    for lesson, digest, phrases in LESSONS:
        raw = checked(COURSES / f'{lesson}.md', digest).decode()
        require(all(phrase in raw for phrase in phrases), 'COURSE_WORDING')
        lessons[lesson] = dict(sha256=digest, phrases=phrases)
    owner = handover.owner_evidence()
    require('持仓有浮盈' in owner['t2_scenario'] and '连续六根守住各自前低' in owner['t2_response'],
            'T2_GIVEN_LONG')
    return dict(lessons=lessons, owner=owner,
                upper_price='COURSE_BEARISH_PRICE_SIDE_QUALITATIVE',
                profit='COURSE_PROFITABLE_POSITION_QUALITATIVE_AND_T2_GIVEN',
                ema_slope='EXACT_HANDOVER_SIGN_RESEARCH_ONLY',
                dif_dea='EXACT_HANDOVER_CONJUNCTION_RESEARCH_ONLY',
                pnl_formula='POSITIVE_REMAINING_GROSS_MARK_RESEARCH_ONLY')


def class_review(row):
    """Compare one S2 prestate. Successful checks never grant a handover."""
    at, known, basis = (AT(row[key]) for key in ('at', 'known', 'basis_since'))
    require(basis < at < known, 'CLOCK')
    proof = row['proof']
    result = dict(baseline=proof['reason'], readiness=None, gates=None, single_gate_removed=None)
    if row['pending']:
        require(not row['receipt'], 'APPROVED_WHILE_EXIT_PENDING')
        return result | dict(readiness='PRESERVE_EXISTING_EXIT')
    six = row['six']
    safe = (len(six) == 6 and row['quantity'] > 0 and AT(six[-1]['at']) == at and
            all(AT(r['basis']) == basis and basis < AT(r['at']) < AT(r['known']) <= known and
                Decimal(r['close']) <= min(Decimal(r['previous_high']), Decimal(r['ema'])) and
                r['cross'] != 'GOLDEN' and (i == 5 or r['status'] == 'HOLD' and not r['orders'])
                for i, r in enumerate(six)) and
            all(AT(a['at']) == AT(b['predecessor']) for a, b in zip(six, six[1:])))
    if not safe:
        return result | dict(readiness='SAFE_PREFIX_UNPROVEN')
    if row['frequency'] not in ('15m', '30m'):
        return result | dict(readiness='NEXT_BASIS_UNREGISTERED')
    upper = row['upper'] and row['upper']['witness']
    if upper is None or not basis < AT(upper['at']) <= AT(upper['known']) < at:
        return result | dict(readiness='STRICT_UPPER_UNPROVEN')
    require(AT(upper['previous_known']) < AT(upper['at']), 'UPPER_PREDECESSOR')
    bucket = proof['next_bucket']
    if not bucket:
        return result | dict(readiness='NEXT_FULL_BUCKET_UNPROVEN')
    require(at <= AT(bucket['start']) < AT(bucket['end']) and known < AT(bucket['end']), 'NEXT_BUCKET')
    if row['gross'] is None:
        return result | dict(readiness='MARKED_GROSS_UNPROVEN')
    gross = Decimal(row['gross'])
    require(gross.is_finite(), 'GROSS_VALUE')
    directional = dict(price_below_ema=Decimal(upper['close']) < Decimal(upper['ema']),
                       ema_falling=Decimal(upper['ema']) < Decimal(upper['previous_ema']),
                       macd_bearish=Decimal(upper['dif']) < Decimal(upper['dea']))
    require(directional == upper['tests'], 'UPPER_TEST_PARITY')
    gates = directional | dict(positive_gross=gross > 0)
    missing = [name for name, passed in gates.items() if not passed]
    standalone = missing[0] if len(missing) == 1 else None
    if row['receipt']:
        require(not missing and proof['reason'] == 'P9_APPROVED', 'APPROVAL_GATE')
        approval, = row['receipt']
        first = row['first_observed_upper']
        require(AT(approval['approval']['known_at']) == known and
                approval['target']['bar_end'] == upper['at'] and AT(first['at']) == AT(bucket['end']) and
                first['frequency'] == approval['target']['frequency'], 'APPROVAL_OBSERVATION')
    return result | dict(readiness='COMPARABLE', gates=gates, single_gate_removed=standalone,
                         gross_sign='POSITIVE' if gross > 0 else 'ZERO' if gross == 0 else 'NEGATIVE',
                         attribution='FROZEN_RESEARCH_TRANSFER_ONLY' if row['receipt'] else
                         'SAME_PRESTATE_THRESHOLD_DISAGREEMENT' if standalone else 'NO_SINGLE_GATE_DIFFERENCE')


def contract_multipliers(ledger):
    """Recover each multiplier from distinct entry/exit prices and booked gross."""
    result = {}
    for path in ledger.rounds.values():
        for leg in path.exits:
            signed_points = Decimal(leg['price']) - Decimal(path.opening['price'])
            if path.side == 'SHORT':
                signed_points = -signed_points
            gross = Decimal(leg['gross'])
            if signed_points == 0:
                require(gross == 0, 'ZERO_EXIT_POINTS')
                continue
            multiplier = gross / (signed_points * leg['quantity'])
            require(multiplier > 0 and result.setdefault(path.contract, multiplier) == multiplier,
                    'MULTIPLIER_FROM_FILLS')
    return result


def gross_from_ledger(row, ledger, multipliers):
    cut = AT(row['at'])
    path = ledger.rounds[row['position_id']]
    close = ledger.closes[path.contract, cut]
    price = Decimal(path.opening['price'])
    quantity = path.quantity(cut)
    mark = Decimal(close['close'])
    require(path.side == 'SHORT' and path.entered < cut and close['position_id'] == path.position and
            AT(close['confirmed_at']) == AT(row['known']) and close['frequency'] == row['frequency'] and
            quantity == row['quantity'] > 0, '84_MARKED_INVENTORY')
    if row['six']:
        require(Decimal(row['six'][-1]['close']) == mark, 'MARK_PARITY')
    multiplier = multipliers[path.contract]
    gross = (price - mark) * quantity * multiplier
    require(row['gross'] is not None and Decimal(row['gross']) == gross, 'MARKED_GROSS_PARITY')
    return dict(open_price=str(price), managed_close=str(mark), multiplier=str(multiplier), quantity=quantity,
                fill_id=path.opening['fill_id'], close_source=close['source_identity'])


def teaching_and_owner_controls():
    sa = json.loads(checked(ROOT / 'output/subing-original-handover/sa2405-course-05.json', SA))
    require(sa['contract'] == 'SA2405' and sa['use'] == 'TEACHING_CONTEXT_NO_ACCOUNT_HANDOVER', 'TEACHING_SCOPE')
    frames = []
    for checkpoint in sa['checkpoints']:
        at = AT(checkpoint['at'])
        seen = {}
        for frequency, bar in checkpoint['by_frequency'].items():
            end = AT(bar['bar_end'])
            require(end <= at, 'TEACHING_ENDPOINT')
            seen[frequency] = dict(bar_end=bar['bar_end'], strictly_prior=end < at,
                                   price_below_ema=Decimal(bar['close']) < Decimal(bar['ema21']))
        frames.append(dict(at=checkpoint['at'], results=seen))
    march = json.loads(checked(ROOT / f'output/subing-original-82/march/{MARCH}.json', MARCH))['owner']
    mark, = (r for r in march['rows'] if r['action'] == 'HANDOVER')
    entry, = (f for f in march['fills'] if f['action'] == 'OPEN')
    at = AT(mark['at'])
    first = next(r for r in march['rows'] if AT(r['at']) > at and r['frequency'] == '30m' and r['market'])
    six = [r for r in march['rows'] if AT(entry['fill_at']) < AT(r['at']) <= at and r['frequency'] == '15m']
    require(march['handover']['response'] == '我会给30分钟' and AT(march['handover']['effective_at']) == at and
            len(six) == 6 and all(Decimal(r['market']['close']) >= Decimal(r['previous_low']) and
                                     r['pending'] == 0 and r['quantity_before'] == r['quantity_after'] == entry['quantity']
                                     for r in six), 'GIVEN_OWNER_CHAIN')
    gross = (Decimal(mark['market']['close']) - Decimal(entry['price'])) * entry['quantity'] * Decimal(entry['contract_multiplier'])
    return dict(teaching=dict(sha256=SA, strictly_prior_only_when_endpoint_is_earlier=True,
                              availability='RETROSPECTIVE_ENDPOINT_NO_FIRST_PUBLICATION_CLOCK', frames=frames),
                owner_given=dict(sha256=MARCH, review=march['handover'], post_fill_15m=[r['at'] for r in six],
                                 first_30m=first['at'], fill=entry['fill_at'], gross=str(gross),
                                 exact_profit_or_upper_sign_causal='NOT_ESTABLISHED'))


def report():
    doc = (ROOT / 'docs/research/subing-original-basis86.md').read_bytes()
    require(sha256(doc.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PROTOCOL, 'PROTOCOL')
    frozen = json.loads(checked(handover.OUTPUT / (SOURCE + '.json'), SOURCE))
    require(frozen['source'] == handover.SOURCE and frozen['protocol'] == handover.PLAN, '85_SOURCE')
    evidence = source_evidence()
    require(evidence['owner'] == frozen['owner'], 'OWNER_EVIDENCE_PARITY')
    results = {}
    for ticks, book in frozen['results'].items():
        pin = handover.replay84.PINS[handover.replay84.chain.PROBE, int(ticks)]
        require(book['account'] == pin, '84_ACCOUNT')
        account = json.loads(checked(handover.replay84.OUTPUT / 'accounts' / (pin + '.json'), pin))
        require(account['protocol'] == handover.replay84.PLAN and account['slippage_ticks'] == int(ticks), '84_POLICY')
        ledger = handover.ob.replay.Ledger(account)
        multipliers = contract_multipliers(ledger)
        require(set(multipliers.values()) == {Decimal(60)}, 'JM_MULTIPLIER')
        rows, firsts = [], []
        for path in book['paths']:
            reviews = [class_review(row) | dict(at=row['at'], basis_since=row['basis_since'],
                        frequency=row['frequency'], gross=row['gross'], upper=row['upper'],
                        next_bucket=row['proof']['next_bucket'], position_id=row['position_id'], anchor=path['anchor'],
                        handover_clock=row['known'], receipted_inventory=gross_from_ledger(row, ledger, multipliers))
                       for row in path['reviewed']]
            for name in sorted({item['single_gate_removed'] for item in reviews if item['single_gate_removed']}):
                firsts.append(min((r for r in reviews if r['single_gate_removed'] == name), key=lambda r: AT(r['at'])))
            rows.extend(reviews)
        require(Counter(row['baseline'] for row in rows) == book['all_roots'], 'S2_SCOPE')
        results[ticks] = dict(account=pin, rows=rows, readiness=Counter(r['readiness'] for r in rows),
                              single_gate_rows=Counter(r['single_gate_removed'] for r in rows if r['single_gate_removed']),
                              single_gate_rounds=Counter(r['single_gate_removed'] for r in firsts),
                              first_single_gate_conflicts=firsts)
    return dict(protocol=PROTOCOL, source=SOURCE, sources=evidence,
                controls=teaching_and_owner_controls(), results=results)


if __name__ == '__main__':
    print(handover.replay84.store(OUTPUT, report()))
