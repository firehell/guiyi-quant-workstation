"""Replay the identified Original capital lesson evidence without creating an order."""
from datetime import datetime
from decimal import Decimal as D
import gzip
from hashlib import file_digest, sha256
import json
import sys

from app.market_data.research_inputs import payload_hash
from guiyi_quant import subing_original_capital16 as capital
from guiyi_quant.subing_one_lot.portfolio import required_margin
from guiyi_quant.subing_original_position_v2 import size_from_stop_risk
from scripts.research import subing_original_capital16_inputs as source
from scripts.research.subing_original_batch6 import publish
from scripts.research.subing_original_risk14 import _facts


MARKET_SHA = '37b510f88e9681e9f7c4e79261b280a814e7fee9f3e763bb85c6064599caebfb'
REPORT = source.OUTPUT / 'report.json'
VIDEOS = {
    '010.3开平仓原则10 .15.mp4': 'f257abc6dfcd206638788f6b4f1d2f252a780132798dfa8d35a28c0e7f3cf114',
    '011.第四节 止损原则 .mp4': '9d85c2b673134ce872c4f797d0b6b6474d3d31bf0586c5096f5c03a7cd6844c7',
    '012.5资金管理 .mp4': '751feffb7ce5d851812db096a7d08514058509ae79f06704549c04fe23033e4a',
    '015.第8节 执行力训练 .mp4': 'a34571bbae4dc5eb27d91f0e8f9bb6958995c6b9182abb83185e62b72d0b51fb',
    '020.13周期选 择.mp4': '35d04290014966b4f8b7d2738ee57a5ce99079d606f865d8ddf7c42a15b67bc7',
}
FRAMES = {
    '010-2030.png': 'a562147ea86773b751797e774e062c385901d26b65e14e5ddbbc28694129868e',
    '011-1913.png': '1ea0697bbaa75ba5bd67b8c4f5d2e3e898b5c292b146bccce678fa6b4693cd4c',
    '011-1925.png': '8b0ea9dd0eedf56bee1ae8155838ee5cff27f6d54223dc7cc72712b31547e69a',
    '011-1946.png': '79360e4654e4a02e1d43c9dbf5b596575ae39da6c8e271b72fd00211aa92910e',
    '011-2550.png': '9de1d47ff60b4f6c814159c7ab80b96dcedd488e424e94f14c23fc847fed9a6b',
    '011-2642.png': '16c2c217453add27f82da068da0f98b1574cb0de963a3b3a6fe2ef1da8fee48a',
    '012-1656.png': 'ceb5e116a1f78011727fe69de9e50ef2cf175f49760b085115a6a42adf57a6f7',
    '015-759.png': '21fcdb0abf03c251995ace8602b2e70562c576bb2a0d76e46d1b69b38f62d1f0',
    '015-782.png': 'a60d8109de6920a79a2a382c22334c6c5fb0689be09073e67429307a8fea38c6',
    '020-1355.png': '21b0412f8cb88027555585b47958932b3185659bf9aece53997f59ed355ed30c',
    '020-2510.png': '60ac4edd5d10ab32aae5ab29f758eec8a449402c5b20d9fa39525394021402b3',
}
TRANSCRIPTS = {
    (16, '010-1800.json'): '95ef76eec829276a714d46a598f70d51867e84931e1a311071009ca431a4d9bc',
    (15, '011-1800.json'): 'ee9a4d99e97b731c27ca9e91d684ca8006d9f11a1d20ac9896a2ef7cdff35985',
    (15, '011-2400.json'): '0e3d5ea2d7460ef4818564ded1abc22388459b64e73155c2e663a26c21a79e03',
    (15, '012-1500.json'): '3d09ee95e271d8cf60b7f006af20a4e84727307c7089365defcdc6a65b3adcd3',
    (15, '015-600.json'): '70842d5c012060ed7cbff0eac1529e77eb80142617e29d8aaed6272bcd88c8df',
    (16, '020-1200.json'): '18eef0659438163cf0d4776716142d8cb7b94aed14efd6cb532f2f6b4c5b7a9d',
    (16, '020-2400.json'): '0cd15b467446777a18a14e48e3ddbdde26fdf509fd9f9dab0fcce24f82e3d965',
}
DT = datetime.fromisoformat


def _verify(checks):
    for path, expected in checks.items():
        with path.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != expected:
                raise ValueError(f'CAPITAL16_EVIDENCE_DRIFT {path.name}')


def _bars(raw):
    if raw['status'] != 'VERIFIED':
        raise ValueError('CAPITAL16_NO_COMPLETED_PHYSICAL_PREFIX')
    rows, end = raw['rows'], DT(raw['cutoff'])
    points = [(r['bar_end'], r['trading_day']) for r in rows]
    if (not points or payload_hash(points) != raw['endpoints_sha256'] or DT(points[-1][0]) != end
            or any(DT(a[0]) >= DT(b[0]) for a, b in zip(points, points[1:]))):
        raise ValueError('CAPITAL16_PHYSICAL_PREFIX_DRIFT')
    return rows


def _oi(raw, terms):
    rows = _bars(raw)
    by_end = {row['bar_end']: row for row in rows}
    high = by_end['2023-10-18T13:05:00+00:00']
    low = by_end['2023-10-19T01:05:00+00:00']
    floor, roof = D(low['low']), D(high['high'])
    if (floor, roof, D(rows[-1]['close'])) != (D(8820), D(8947), D(8666)):
        raise ValueError('CAPITAL16_OI_ANCHOR_DRIFT')
    midpoint = capital.range_midpoint(floor, roof)
    entry, stop, budget = D(8833), D(8883), D(5000)
    found = [r['bar_end'] for r in rows if DT(low['bar_end']) < DT(r['bar_end']) and D(r['low']) <= entry <= D(r['high'])]
    if len(found) <= 1 or D(rows[-1]['high']) >= entry:
        raise ValueError('CAPITAL16_OI_HYPOTHETICAL_ENTRY_CLOCK_BOUNDARY')
    snapshot = terms['OI2401:2023-10-20']
    facts = _facts(snapshot['facts'])
    if (facts.physical_contract, str(facts.trading_day), snapshot['known_at']) != ('OI2401', raw['trading_day'], None):
        raise ValueError('CAPITAL16_OI_DATED_TERMS_IDENTITY')
    nominal = size_from_stop_risk(risk_budget=budget, stop_distance=stop - entry, multiplier=facts.multiplier)
    risk, lots = capital.fee_only_bound(entry, stop, 'SHORT', facts, budget)
    margin = required_margin(entry, facts, 'SHORT')
    return dict(contract=raw['contract'], frequency='5m', cursor=rows[-1], cursor_screen=dict(
        open=8674, high=8676, low=8663, close=8666, volume=9431, ma21='8737.71'),
        cursor_mds_sma21=sum(D(r['close']) for r in rows[-21:]) / 21,
        marked_range_high=high, marked_range_low=low, exact_midpoint=midpoint, midpoint_is_exchange_tick=midpoint % facts.tick_size == 0,
        course_entry=entry, course_stop=stop, course_budget=budget, nominal_per_lot=nominal.stop_loss_per_lot,
        nominal_ceiling_lots=nominal.quantity, overlapping_bars_after_both_extrema=found,
        dated_terms_zero_slippage_sensitivity=dict(fee_and_price_loss_per_lot=risk, lots=lots,
                                                   margin_per_lot=margin, margin_for_that_lot_count=margin * lots),
        dated_execution=snapshot, order_or_actual_entry_proven=False, anchor_as_of_actual_decision_proven=False,
        executable_size=None, missing=['ENTRY_OR_DECISION_AT', 'SAME_CLOCK_TECHNICAL_STOP_APPROVAL', 'EXECUTION_RECEIPT_CLOCK',
                                       'SLIPPAGE_POLICY', 'MAXIMUM_ORDER', 'AVAILABLE_MARGIN'])


def _cf(raw, terms):
    rows = _bars(raw)
    points = {'2023-10-11': ('17262.62', 17350), '2023-10-12': ('17235.95', None), '2023-10-17': ('17183.57', 17000)}
    result = []
    for trading_day, (screen, narrated) in points.items():
        i, = (n for n, row in enumerate(rows) if row['trading_day'] == trading_day)
        prefix = rows[:i+1]
        sma = sum(D(row['close']) for row in prefix[-21:]) / 21
        if len(prefix) < 21 or f'{sma:.2f}' != screen:
            raise ValueError('CAPITAL16_CF_SCREEN_MA21_MISMATCH')
        result.append(dict(bar=prefix[-1], screen_ma21=screen, reproduced_sma21=sma, spoken_stop=narrated,
                           distance_vs_ma21=D(narrated) - sma if narrated else None,
                           dated_execution=terms[f'CF2401:{trading_day}'],
                           scope='FOLLOW_ON_PROTECTION' if trading_day.endswith('-17') else 'LESSON_HISTORY_POINT'))
    return dict(contract=raw['contract'], frequency='1d', cursors=result, first_cursor_horizontal_quote=17259,
                anchor_method='SHORT_STOP_WITH_BUFFER_ABOVE_COMPLETED_SMA21_IN_THIS_DAILY_EXAMPLE',
                executable_size=None, missing=['ENTRY_OR_DECISION_AT', 'BUDGET', 'BUFFER_SELECTION_RULE', 'AVAILABLE_MARGIN'])


def _iron(first, second, alt):
    for row in (first, second):
        if row['status'] != 'BEFORE_PHYSICAL_LISTING' or row['contract'] != 'I2409' or row['trading_day'] >= row['listed']:
            raise ValueError('CAPITAL16_IRON_PHYSICAL_SCOPE')
    return dict(screen='I2409', cursors=[first, second], physical_alternative_for_comparison_only=_bars(alt)[-2:],
                cited_range_points=20, technical_stop=None, initial_anchor_proven=False,
                missing='SCREEN_SYMBOL_PRECEDES_PHYSICAL_LISTING_NO_PROVEN_REMAP')


def _allocation_examples():
    course_capital = D('4000000')
    approx_margin = D(5000)
    sizes = (30, 50, 60, 80, 100)
    return {'010': dict(cash_denominator=course_capital, approximate_margin_per_lot=approx_margin,
                         estimated_group_margin={str(q): approx_margin * q for q in sizes},
                         stated_example_margin_over_capital={str(q): capital.occupied_margin_fraction(approx_margin*q, course_capital)
                                                             for q in sizes},
                         named_single_product_fraction=D('.30'), cap_language='SOFT_PREFER_IDEALLY_OR_GENERALLY',
                         initial_rule='DO_NOT_START_HEAVY_NO_FIXED_INITIAL_LOTS',
                         add_rule='RETEST_EFFECTIVE_BREAKOUT_AND_SECOND_CONFIRMATION_NO_CONSECUTIVE_ADDS',
                         generic_denominator_proven=False, added_lot_or_interval_rule_proven=False,
                         personal_trade_identity_proven=False),
            '012': dict(personal_overnight_fraction_range=['.30', '.50'], suggested_overnight_fraction='.20',
                        scope='PERSONAL_DESCRIPTION_AND_PEER_SUGGESTION', mandatory_limit=None,
                        generic_denominator_proven=False),
            '020': dict(method='INTRADAY_MEAN_ABOVE_OR_BELOW_BY_A_FEW_POINTS_AND_SMALL_ENTRY_PERIOD_PROTECTION',
                        quantitative_buffer=None, initial_order_time_proven=False)}


def replay():
    _verify({**{source.COURSE / name: digest for name, digest in VIDEOS.items()},
             **{source.OUTPUT / 'screens' / name: digest for name, digest in FRAMES.items()},
             **{source.OUTPUT.parents[1] / f'subing-original-evidence-{batch}/course-index' / name: digest
                for (batch, name), digest in TRANSCRIPTS.items()}})
    raw = gzip.decompress(source.INPUT.read_bytes())
    if sha256(raw).hexdigest() != MARKET_SHA:
        raise ValueError('CAPITAL16_MARKET_IDENTITY_DRIFT')
    market = json.loads(raw)
    series = market['series']
    for data, (product, contract, freq, at) in zip(series, source.REQUESTS, strict=True):
        if (data['product'], data['contract'], data['frequency'], DT(data['cutoff'])) != (
                product, contract, freq, DT(at).replace(tzinfo=source.SHANGHAI)):
            raise ValueError('CAPITAL16_MARKET_CASE_SCOPE')
    if market['scope'] != source.SCOPE:
        raise ValueError('CAPITAL16_MARKET_SOURCE_SCOPE')
    oi, cf, iron_a, iron_b, alt = series
    return dict(policy=capital.POLICY, scope=source.SCOPE, market_sha256=MARKET_SHA, videos_sha256=VIDEOS,
                screen_sha256=FRAMES, transcripts_sha256={f'{batch}/{name}': h for (batch, name), h in TRANSCRIPTS.items()},
                market_sources=[{k: v for k, v in row.items() if k != 'rows'} | {'row_count': len(row.get('rows', ())) }
                                for row in series], dated_terms_source_sha256=market['terms_source_sha256'],
                oil_midpoint_case=_oi(oi, market['terms']), cotton_buffer_case=_cf(cf, market['terms']),
                iron_volatility_examples=_iron(iron_a, iron_b, alt), class_funding_notes=_allocation_examples(),
                original_risk_rule_verified_for_all_scopes=False, independent_score=None, orders=[])


def main():
    raw = source.encode(replay())
    if sys.argv[1:] == ['--write']:
        if not REPORT.exists():
            publish(REPORT, raw)
        elif REPORT.read_bytes() != raw:
            raise ValueError('CAPITAL16_REPORT_DRIFT')
        print(sha256(raw).hexdigest())
    elif not sys.argv[1:]:
        sys.stdout.buffer.write(raw)
    else:
        sys.exit('expected --write or no arguments')


if __name__ == '__main__':
    main()
