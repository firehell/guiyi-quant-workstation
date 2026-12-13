"""Review S6's one approved box revision and S7's completed geometric annotation."""

from dataclasses import asdict

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding28 as holding
from scripts.research import subing_original_structure27 as old


BOX_BREAK = old.datetime.fromisoformat('2025-12-10T15:00:00+08:00')
BOX_REENTRY = old.datetime.fromisoformat('2025-12-10T22:00:00+08:00')


def replay(data, points, answers):
    if any(answers[key].split(' ｜', 1)[0] != '认可图中标注及确认时点' for key in ('S6', 'S7')):
        raise ValueError('STRUCTURE28_OWNER_NOT_CONFIRMED')
    _, clocks, warm, factors, sources = data
    freq = old.FREQUENCY
    rows, prefix = factors[freq], warm[freq]
    a, b, box_point, _, _ = old._prefix(prefix, rows, old.BOX_AT)
    c, d, low_point, _, _ = old._prefix(prefix, rows, old.BOTTOM_AT)
    box = b.market.range_candidate
    low = low_point.bottom
    break_point, reentry = points[freq][BOX_BREAK], points[freq][BOX_REENTRY]
    broken = break_point.box_break
    if (box is None or box == a.market.range_candidate or box.lower_proof.confirmed_bar_end != old.BOX_AT
            or box.lower_proof.confirmed_at != box_point.confirmed_at
            or (box.lower_proof.lower, box.upper) != (old.D(1074), old.D('1099.5'))
            or broken is None or broken.box != box or not box_point.confirmed_at < broken.bar_end
            or reentry.box_reentry != broken or not broken.known_at < reentry.bar_end
            or not broken.close < box.lower_proof.lower < reentry.close < box.upper
            or low is None or low != points[freq][old.BOTTOM_AT].bottom
            or c.latest_pivot != low.prior or d.latest_pivot != low.recent
            or not low.prior.bar_end < low.recent.bar_end < low.known_bar_end == old.BOTTOM_AT):
        raise ValueError('STRUCTURE28_APPROVED_GEOMETRY_DRIFT')

    for event in (old.BOX_AT, BOX_BREAK, BOX_REENTRY, old.BOTTOM_AT):
        day = old.date.fromisoformat(rows[event]['trading_day'])
        if event not in clocks[day][freq].management_ends:
            raise ValueError('STRUCTURE28_COMPLETED_CLOCK')

    previous_at = tuple(rows)[tuple(rows).index(old.BOTTOM_AT) - 1]
    prior, current = rows[previous_at], rows[old.BOTTOM_AT]
    from guiyi_quant.indicators.subing_macd import cross_point
    cross = cross_point((prior['dif'], prior['dea']), current['dif'], current['dea'])
    report = _wire(dict(
        market_sha256=sources, frequency=freq,
        S6=dict(review='APPROVED_EXACT_BOX_REVISION', box=asdict(box),
                known_at=box_point.confirmed_at, break_event=asdict(broken),
                reentry=dict(bar_end=reentry.bar_end, known_at=reentry.confirmed_at, close=reentry.close),
                prefix_sha256=payload_hash(asdict(b))),
        S7=dict(review='APPROVED_PIVOT_ANNOTATION', pivots=asdict(low),
                known_at=low_point.confirmed_at, simultaneous_cross=cross.cross,
                simultaneous_cross_height=cross.height,
                strategy_divergence=holding.FAR_UNKNOWN if cross.cross == 'GOLDEN' and cross.height < 0
                else 'NO_ADVERSE_CROSS_AT_ANNOTATION',
                prefix_sha256=payload_hash(asdict(d))),
        independent_score=None,
    ))
    return report, broken


def cross_card(code, data, origin, management, fills, transfers):
    """Render only through the completed cross, with no interpolation of trade time."""
    from base64 import b64decode, b64encode
    from guiyi_quant.indicators.subing_macd import cross_point

    _, clocks, _, factors, sources = data
    frequency, at = management['period'], old.datetime.fromisoformat(management['at'])
    rows = list(row for end, row in factors[frequency].items() if end <= at)[-32:]
    previous, last = rows[-2:]
    cross = cross_point((previous['dif'], previous['dea']), last['dif'], last['dea'])
    close, ema, high = old.D(last['close']), old.D(str(last['ema'])), old.D(previous['high'])
    day = old.date.fromisoformat(last['trading_day'])
    if (old.datetime.fromisoformat(last['bar_end']) != at or at not in clocks[day][frequency].management_ends
            or cross.cross != 'GOLDEN' or not cross.height < 0 or not close < min(ema, high)
            or (close, ema, high) != tuple(old.D(management[key]) for key in ('close', 'ema21', 'previous_high'))):
        raise ValueError('STRUCTURE28_CROSS_CHART_DRIFT')
    visible = [dict(row, ema21=row['ema'], histogram=2 * (old.D(str(row['dif'])) - old.D(str(row['dea']))))
               for row in rows]
    prefix, encoded = old.charts.svg_chart(visible).split(',', 1)
    limit = max(abs(float(row[key])) for row in visible for key in ('dif', 'dea', 'histogram')) * 1.06
    x = 80 + (len(visible) - 1.5 + cross.fraction) * 824 / len(visible)
    y = 351 - (cross.height + limit) / (2 * limit) * 90
    marker = (f'<circle cx="{x:.2f}" cy="{y:.2f}" r="5" fill="white" stroke="#642294" stroke-width="2"/>'
              f'<text x="{x - 9:.2f}" y="{y - 8:.2f}" text-anchor="end" fill="#642294">{cross.height:+.3f}</text>')
    image = prefix + ',' + b64encode((b64decode(encoded).decode().removesuffix('</svg>') + marker + '</svg>').encode()).decode()
    entry_fill = old.datetime.fromisoformat(fills[0]['at'])
    last_transfer = next((move for move in reversed(transfers) if old.datetime.fromisoformat(move['at']) < at), None)
    context = f'历史回放中，假设于 {old._caption(entry_fill)} 模拟开空 {fills[0]["quantity"]} 手，本根收盘前余 {management["quantity"]} 手。'
    if last_transfer is not None:
        context += f'{old._caption(old.datetime.fromisoformat(last_transfer["at"]))} 模拟转 {frequency[:-1]} 分钟管理。'
    detail = (f'{old._caption(at)} 收盘确认，交点 {cross.height:+.3f}。收盘 {close:.1f}，'
              f'低于 EMA21 {ema:.2f} 和紧邻前高 {high:.1f}。{context}'
              '这根金叉够远、算苏冰策略背离吗？此时如何处理余仓？')
    return dict(code=code, title=f'焦煤 JM2605 · {frequency[:-1]} 分钟空头持仓金叉',
                detail=detail, image=image, at=at, confirmed_at=old.datetime.fromisoformat(management['exit']['confirmed_at']),
                previous_at=old.datetime.fromisoformat(previous['bar_end']), height=cross.height,
                interpolation_fraction=cross.fraction, close=close, ema21=ema, previous_high=high,
                given_opening=True, entry_at=origin, entry_fill_at=entry_fill, quantity=management['quantity'],
                source_sha256=sources[frequency + '.json'])
