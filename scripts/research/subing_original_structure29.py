"""Display completed long-side adverse crosses from archived training bars."""

from base64 import b64decode, b64encode
from datetime import date, datetime
from decimal import Decimal as D

from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_original_structure27 as charts


def cross_card(code, data, origin, management, fills, *, frequency='15m'):
    _, clocks, _, factors, sources = data
    at = management['at']
    rows = [row for end, row in factors[frequency].items() if end <= at][-32:]
    previous, last = rows[-2:]
    cross = cross_point((previous['dif'], previous['dea']), last['dif'], last['dea'])
    close, ema, low = D(last['close']), D(str(last['ema'])), D(previous['low'])
    day = date.fromisoformat(last['trading_day'])
    if (datetime.fromisoformat(last['bar_end']) != at or at not in clocks[day][frequency].management_ends
            or cross.cross != 'DEATH' or not cross.height > 0 or not close > max(ema, low)
            or (close, ema, low) != tuple(management[key] for key in ('close', 'ema21', 'previous_low'))):
        raise ValueError('STRUCTURE29_DEATH_CROSS_ISOLATION')
    visible = [dict(row, ema21=row['ema'], histogram=2 * (D(str(row['dif'])) - D(str(row['dea']))))
               for row in rows]
    prefix, encoded = charts.charts.svg_chart(visible).split(',', 1)
    limit = max(abs(float(row[key])) for row in visible for key in ('dif', 'dea', 'histogram')) * 1.06
    x = 80 + (len(visible) - 1.5 + cross.fraction) * 824 / len(visible)
    y = 351 - (cross.height + limit) / (2 * limit) * 90
    marker = (f'<circle cx="{x:.2f}" cy="{y:.2f}" r="5" fill="white" stroke="#642294" stroke-width="2"/>'
              f'<text x="{x - 9:.2f}" y="{y - 8:.2f}" text-anchor="end" fill="#642294">{cross.height:+.3f}</text>')
    svg = b64decode(encoded).decode().removesuffix('</svg>')
    image = prefix + ',' + b64encode((svg + marker + '</svg>').encode()).decode()
    entry = fills[0]
    quantity = management['quantity']
    context = f'历史回放中，假设于 {charts._caption(entry["at"])} 模拟开多 {entry["quantity"]} 手，本根收盘前余 {quantity} 手。'
    detail = (f'{charts._caption(at)} 收盘确认，交点 {cross.height:+.3f}。收盘 {close:.1f}，'
              f'高于 EMA21 {ema:.2f} 和紧邻前低 {low:.1f}。{context}'
              '这根死叉够远、算苏冰策略背离吗？此时如何处理余仓？')
    return dict(code=code, title=f'焦煤 JM2605 · {frequency[:-1]} 分钟多头持仓死叉',
                detail=detail, image=image, at=at, confirmed_at=datetime.fromisoformat(management['exit']['confirmed_at']),
                previous_at=datetime.fromisoformat(previous['bar_end']), height=cross.height,
                interpolation_fraction=cross.fraction, close=close, ema21=ema, previous_low=low,
                given_opening=True, entry_at=origin, entry_fill_at=entry['at'], quantity=quantity,
                source_sha256=sources[frequency + '.json'])
