"""Opened physical JM history only. Calibration examples carry no independent score."""
from base64 import b64decode, b64encode
from dataclasses import asdict
from decimal import Decimal as D

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_entry29 as policy
from scripts.research import subing_original_entry28 as entry
from scripts.research import subing_original_five21 as tape
from scripts.research import subing_original_short_review as charts

# Post-hoc coverage probes, never sent to an execution account.
SHORT = (
    ('K2', '2025-02-11T10:35:00+08:00'),
    ('FLAT_A', '2025-02-17T09:35:00+08:00'),
    ('FLAT_B', '2025-02-25T14:00:00+08:00'),
    ('RISING', '2025-02-25T22:45:00+08:00'),
    ('K3', '2025-02-27T09:30:00+08:00'),
)
GEOMETRY = (('A28', '2025-07-22T13:45:00+08:00'), ('A29', '2025-07-24T14:30:00+08:00'))


def _series(data, contract, frequency, cutoff):
    block, = (row for row in data['segments'] if row['contract'] == contract
              and row['since'] <= str(cutoff.date()) <= row['through'])
    series, = (row for row in block['series'] if row['frequency'] == frequency)
    return block, series


def short_examples():
    from scripts.research import subing_original_owner28 as owner

    answers = owner.report()['answers']
    k2 = next(f.market for key, f, *_ in entry._public_short_cards(answers) if key == 'K2')
    if answers['K2'] != '近零｜开空｜':
        raise ValueError('EXAMPLES29_K2_LABEL')
    data = tape.load()
    table = {}
    for name, stamp in SHORT:
        cutoff = tape.DT(stamp)
        block, sequence = _series(data, 'JM2505', '5m', cutoff)
        frames = list(tape._frames(block, sequence, through=cutoff))
        (prior, owned), (bar, current) = frames[-2:]
        point = tape.cross_point((prior.dif, prior.dea), bar.dif, bar.dea)
        high = entry._pivot([r for r, active in frames[:-1] if active])
        if (not owned or not current or point.cross != 'DEATH' or bar.end != cutoff
                or prior.end != bar.previous_end or not prior.known < bar.end or high is None
                or not high['pivot_at'] < high['confirmed_at'] < bar.end or bar.high >= high['price']):
            raise ValueError(f'EXAMPLES29_PRIOR_HIGH:{name}')
        market = entry.ShortFacts('jm', bar.contract, bar.frequency, bar.trading_day, bar.end, bar.known,
                                  prior.end, prior.known, f'{bar.source}:{bar.end.isoformat()}', f'{prior.source}:{prior.end.isoformat()}',
                                  D(str(point.height)), bar.close, bar.average, prior.average, 'UNPROVEN',
                                  bar.volume, prior.volume)
        if name == 'K2':
            if (k2.contract, k2.bar_end, k2.height, k2.close, k2.source) != (
                    market.contract, market.bar_end, market.height, market.close, market.source):
                raise ValueError('EXAMPLES29_K2_SOURCE')
            anchor = entry.GeometryAnchor(name, k2, 'SHORT', 'NEAR')
            continue
        facts = entry.EntryFacts(market, 'SHORT', 'SMA21')
        verdict = policy.evaluate_entry(facts, (anchor,), as_of=bar.known)
        opposite = entry.GeometryAnchor('other-side', anchor.market, 'LONG', 'NEAR')
        negative = policy.evaluate_entry(facts, (opposite,), as_of=bar.known)
        if (verdict.geometry != 'NEAR' or verdict.intent is not None or negative.near_donors
                or negative.action == 'OPEN_SHORT' or not anchor.market.confirmed_at < bar.end):
            raise ValueError('EXAMPLES29_SCOPE')
        table[name] = dict(market=asdict(market), high=high, verdict=asdict(verdict),
                           wrong_side=negative.action, slope=market.slope)
    if {key: row['verdict']['action'] for key, row in table.items()} != {
            'FLAT_A': 'OBSERVE', 'FLAT_B': 'OBSERVE', 'RISING': 'DO_NOT_OPEN', 'K3': 'OPEN_SHORT'}:
        raise ValueError('EXAMPLES29_ACTION_SCOPE')
    return _wire(dict(rows=table, source=tape.MARKET_SHA, calibration='K2', intent=None, independent_score=None))


def _chart(rows, point):
    header, code = charts.svg_chart(rows).split(',', 1)
    curve = b64decode(code).decode().removesuffix('</svg>')
    limit = max(abs(float(row[k])) for k in ('dif', 'dea', 'histogram') for row in rows) * 1.06
    x = 80 + (len(rows) - 1.5 + point.fraction) * 824 / len(rows)
    y = 351 - (point.height + limit) * 45 / limit
    marker = (f'<circle cx="{x:.2f}" cy="{y:.2f}" r="5" stroke="#642294" fill="white" stroke-width="2"/>'
              f'<text x="{x-9:.2f}" y="{y+16:.2f}" text-anchor="end" fill="#642294">{point.height:+.3f}</text>')
    return header + ',' + b64encode((curve + marker + '</svg>').encode()).decode()


def positive_cards():
    data = tape.load()
    cards = []
    for name, stamp in GEOMETRY:
        cutoff = tape.DT(stamp)
        block, sequence = _series(data, 'JM2509', '15m', cutoff)
        kernel = tape.old.SubingThs15mKernel(frequency='15m')
        state = kernel.initial_state()
        rows = []
        for raw in sequence['rows']:
            if tape.DT(raw[0]) > cutoff:
                break
            row = dict(zip(tape.inputs.FIELDS, raw, strict=True))
            state, point = kernel.step(state, float(row['close']), bar_end=row['bar_end'])
            if row['trading_day'] in block['days'] and point.ready and point.valid:
                rows.append(dict(row, ema21=point.ema21, dif=point.dif, dea=point.dea,
                                 histogram=2 * (D(str(point.dif)) - D(str(point.dea)))))
        a, b = rows[-2:]
        cross = tape.cross_point((a['dif'], a['dea']), b['dif'], b['dea'])
        if (len(rows) < 32 or tape.DT(b['bar_end']) != cutoff or cross.cross != 'GOLDEN'
                or cross.height <= 0 or not b['ema21'] > a['ema21']):
            raise ValueError('EXAMPLES29_VERIFIED_POSITIVE_CROSS')
        visible = rows[-32:]
        detail = (f"{charts.time_text(b)} 收盘，交点 {cross.height:+.3f}。"
                  "只判断这次金叉离零轴的距离，不判断开仓。")
        cards.append(dict(code=name, title='焦煤 JM2509 · 15 分钟金叉', detail=detail, at=cutoff,
                          height=cross.height, prefix_sha256=payload_hash(rows), image=_chart(visible, cross)))
    return tuple(cards)


def short_cards():
    """Two unlabelled 15m death crosses, with the last strictly prior 30m completion."""
    from scripts.research import subing_original_holding17 as archive

    _, clocks, _, factors, sources = archive._archive()
    cards = []
    for code, stamp in (('A30', '2025-12-11T13:45:00+08:00'), ('A31', '2025-12-17T14:45:00+08:00')):
        cutoff = tape.DT(stamp)
        rows = [row for at, row in factors['15m'].items() if at <= cutoff][-32:]
        expected = max(t for day in clocks.values() for t in day['30m'].management_ends if t < cutoff)
        upper = factors['30m'][expected]
        a, b = rows[-2:]
        point = tape.cross_point((a['dif'], a['dea']), b['dif'], b['dea'])
        if (len(rows) != 32 or tape.DT(b['bar_end']) != cutoff or point.cross != 'DEATH'
                or not a['ema'] > b['ema'] or tape.DT(upper['bar_end']) != expected
                or D(upper['close']) >= D(str(upper['ema']))):
            raise ValueError('EXAMPLES29_SHORT_CHART')
        visible = [dict(row, ema21=row['ema'], histogram=2 * (D(str(row['dif'])) - D(str(row['dea']))))
                   for row in rows]
        detail = (f"{charts.time_text(b)} 收盘，交点 {point.height:+.3f}。"
                  f"已完成的 30 分钟线截至 {charts.time_text(upper)}，收 {D(upper['close']):.1f}，"
                  f"EMA21 为 {upper['ema']:.2f}。假设空仓，你会怎么做？")
        cards.append(dict(code=code, title='焦煤 JM2605 · 15 分钟死叉', detail=detail, at=cutoff,
                          height=point.height, upper_end=expected, source=sources['15m.json'],
                          upper_source=sources['30m.json'], prefix_sha256=payload_hash(rows), image=_chart(visible, point)))
    return tuple(cards)


def range_example():
    """Match actual completed closes on two clocks before asking about P15's period."""
    from scripts.research import subing_original_holding17 as archive
    from scripts.research import subing_original_intraday29 as intraday

    day = '2026-01-23'
    case, = [item for item in intraday.report()['cases'] if item['day'] == day]
    lower, upper = D(case['lower']), D(case['upper'])
    first = tape.DT(case['first_close_end']).astimezone(charts.TZ)
    _, _, _, frames, _ = archive._archive()
    second = next(at.astimezone(charts.TZ) for at, b in frames['15m'].items()
                  if b['trading_day'] == day and at > tape.DT(case['range_known_at'])
                  and not lower <= D(b['close']) <= upper)
    if not first < second or first.date() != second.date():
        raise ValueError('EXAMPLES29_RANGE_CLOCKS')
    return (f'{first.month} 月 {first.day} 日夜盘，焦煤首 15 分钟区间为 {lower:.1f} 至 {upper:.1f}。'
            f'按 1 分钟收盘，{first:%H:%M} 首次越界。按 15 分钟收盘，{second:%H:%M} 才首次越界。'
            '你按哪档收盘认定？')


def third_break():
    from scripts.research import subing_original_holding17 as archive

    at = tape.DT('2025-12-22T22:30:00+08:00')
    frames = archive._archive()[3]['15m']
    rows = [r for end, r in frames.items() if end <= at][-32:]
    close = D(rows[-1]['close'])
    low = D(rows[-2]['low'])
    ema = rows[-1]['ema']
    if (len(rows) != 32 or tape.DT(rows[-1]['bar_end']) != at
            or not D(str(ema)) < close < low
            or [D(b['close']) < D(a['low']) for a, b in zip(rows[-5:], rows[-4:])] != [True, False, True, True]):
        raise ValueError('EXAMPLES29_THIRD_BREAK')
    visible = [dict(r, ema21=r['ema'], histogram=2 * (D(str(r['dif'])) - D(str(r['dea'])))) for r in rows]
    return dict(code='B20', title='焦煤 JM2605 · 第三次收破前低',
                detail=(f'{charts.time_text(rows[-1])}，15 分钟管理。假设多单 4 手，21:45 首破减 1，'
                        '22:00 守住，22:15 再破又减 1，均已模拟成交。'
                        f'这根收 {close:.1f}，低于前低 {low:.1f}，仍高于 EMA21 {ema:.2f}。余下 2 手怎么处理？'),
                image=charts.svg_chart(visible))
