"""Two shape-only calibration charts from completed JM2605 training bars."""

from base64 import b64decode, b64encode
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal as D

from scripts.research import subing_original_holding17 as archive
from scripts.research import subing_original_short_review as charts
from scripts.research import subing_original_short_structure as structure


FREQUENCY = '30m'
BOX_AT = datetime.fromisoformat('2025-12-09T22:30:00+08:00')
BOTTOM_AT = datetime.fromisoformat('2025-12-12T22:30:00+08:00')


def _prefix(warm, factors, at):
    selected = {end: row for end, row in factors.items() if end <= at}
    if not selected or next(reversed(selected)) != at or len(selected) < 32:
        raise ValueError('STRUCTURE27_COMPLETED_PREFIX')
    rows = tuple(structure._input_bars(selected.values(), FREQUENCY))
    rows = (replace(rows[0], previous_bar_end=warm[-1].bar_end), *rows[1:])
    warmed, _ = structure._scan(FREQUENCY, warm)
    before, _ = structure._scan(FREQUENCY, rows[:-1], warmed)
    after, point = structure.short.step(before, rows[-1])
    visible = [dict(row, ema21=row['ema'], histogram=2 * (D(str(row['dif'])) - D(str(row['dea']))))
               for row in tuple(selected.values())[-32:]]
    return before, after, point, selected, visible


def _caption(at):
    return at.astimezone(charts.TZ).strftime('%m 月 %d 日 %H:%M')


def _overlay(rows, *, levels=(), pivots=()):
    header, payload = charts.svg_chart(rows).split(',', 1)
    original = b64decode(payload).decode()
    low = min(float(row[field]) for row in rows for field in ('low', 'ema21'))
    high = max(float(row[field]) for row in rows for field in ('high', 'ema21'))
    pad = (high - low) * .04
    limit = max(abs(float(row[field])) for row in rows for field in ('dif', 'dea', 'histogram')) * 1.06
    color = '#642294'
    tags = [f'<g stroke="{color}" fill="{color}" aria-label="校准标注">']
    for label, value in levels:
        y = 221 - (float(value) - low + pad) / (high - low + 2 * pad) * 189
        tags.append(f'<line x1="80" x2="904" y1="{y:.2f}" y2="{y:.2f}" stroke-dasharray="5 4"/>'
                    f'<text x="888" y="{y - 4:.2f}" text-anchor="end" stroke="none">{label} {value:.1f}</text>')
    for label, pivot in pivots:
        i = next(i for i, row in enumerate(rows) if datetime.fromisoformat(row['bar_end']) == pivot.bar_end)
        x = 80 + (i + .5) * 824 / len(rows)
        price_y = 221 - (float(pivot.low) - low + pad) / (high - low + 2 * pad) * 189
        dif_y = 351 - (float(pivot.dif) + limit) / (2 * limit) * 90
        for y in (price_y, dif_y):
            tags.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="4" fill="white" stroke-width="2"/>'
                        f'<text x="{x + 7:.2f}" y="{y - 7:.2f}" stroke="none">{label}</text>')
    tags.append('</g>')
    return header + ',' + b64encode((original.removesuffix('</svg>') + ''.join(tags) + '</svg>').encode()).decode()


def cards():
    """Return the two HTML-embeddable calibration cards without opening blind inputs."""
    _, clocks, warm, factors, _ = archive._archive()
    before, after, point, source, rows = _prefix(warm[FREQUENCY], factors[FREQUENCY], BOX_AT)
    box = after.market.range_candidate
    latest = before.market.range_candidate
    if (box is None or latest is not None and latest.box_id == box.box_id
            or box.lower_proof.confirmed_bar_end != BOX_AT or box.lower_proof.confirmed_at != point.confirmed_at
            or (box.lower_proof.lower, box.upper) != (D(1074), D('1099.5'))
            or BOX_AT not in clocks[date.fromisoformat(source[BOX_AT]['trading_day'])][FREQUENCY].management_ends):
        raise ValueError('STRUCTURE27_BOX_PROOF')
    s6 = ('S6', '焦煤 JM2605 · 30 分钟候选箱体',
          f'{_caption(BOX_AT)} 收盘。紫色虚线为候选上沿 {box.upper:.1f}、下沿 {box.lower_proof.lower:.1f}。'
          '到这根收完时，你认这个箱体成立吗？如果认，边界或成立时点需要改吗？',
          _overlay(rows, levels=(('上沿', box.upper), ('下沿', box.lower_proof.lower))))
    _, _, point, source, rows = _prefix(warm[FREQUENCY], factors[FREQUENCY], BOTTOM_AT)
    bottom = point.bottom
    if (bottom is None or bottom.known_bar_end != BOTTOM_AT or bottom.known_at != point.confirmed_at
            or not bottom.prior.bar_end < bottom.recent.bar_end < BOTTOM_AT
            or BOTTOM_AT not in clocks[date.fromisoformat(source[BOTTOM_AT]['trading_day'])][FREQUENCY].management_ends):
        raise ValueError('STRUCTURE27_BOTTOM_PROOF')
    a, b = bottom.prior, bottom.recent
    for pivot in (a, b):
        row = source[pivot.bar_end]
        if (D(row['low']), D(str(row['dif']))) != (pivot.low, pivot.dif):
            raise ValueError('STRUCTURE27_PIVOT_MARKET_PROOF')
    s7 = ('S7', '焦煤 JM2605 · 30 分钟候选底背离',
          f'A 点 {_caption(a.bar_end)}，最低 {a.low:.1f}、DIF {a.dif:.3f}。B 点 {_caption(b.bar_end)}，'
          f'最低 {b.low:.1f}、DIF {b.dif:.3f}。图截到 {_caption(BOTTOM_AT)} 收盘，当时两个低点和右侧柱已经可见。'
          '到这根收完时，你认底背离已成立吗？这两个低点或确认时点需要改吗？',
          _overlay(rows, pivots=(('A', a), ('B', b))))
    return s6, s7
