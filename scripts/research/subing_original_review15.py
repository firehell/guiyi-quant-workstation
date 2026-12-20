"""One sealed question, unanswered review 14 topics and two historical geometry checks."""
from decimal import Decimal as D
from hashlib import sha256
import json
import re

from scripts.research import subing_original_examples29 as examples
from scripts.research import subing_original_holding17 as archive
from scripts.research import subing_original_owner30 as owner
from scripts.research import subing_original_review13 as form

tape = examples.tape
PAGE = owner.intake.ROOT / 'subing-original-evidence-30/public/review-15.html'
SEAL = 'f513ba906be6044348edf31cf0385534d5f549b16eb93d2777c99dff65fa2091'
RECEIPT = '92826745a2aa994f63f986fb90bfff9195147a1aff78eaed08078f13763c2822'


def boundary_cards():
    """Compare similar positive intersections at different price scales. No subsequent bars."""
    data = tape.load()
    cards = []
    for key, contract, stamp, day, height in (
        ('A33', 'JM2401', '2023-08-23T10:45', '2023-08-23', '19.111'),
        ('A34', 'JM2509', '2025-07-24T21:15', '2025-07-25', '19.459'),
    ):
        at = tape.DT(stamp + ':00+08:00')
        block, series = examples._series(data, contract, '15m', at)
        kernel = tape.old.SubingThs15mKernel(frequency='15m')
        state, bars = kernel.initial_state(), []
        for raw in series['rows']:
            if tape.DT(raw[0]) > at:
                break
            row = dict(zip(tape.inputs.FIELDS, raw, strict=True))
            state, point = kernel.step(state, float(row['close']), bar_end=row['bar_end'])
            if row['trading_day'] in block['days'] and point.ready and point.valid:
                bars.append(dict(row, ema21=point.ema21, dif=point.dif, dea=point.dea,
                                 histogram=2 * (D(str(point.dif)) - D(str(point.dea)))))
        a, b = bars[-2:]
        cross = tape.cross_point((a['dif'], a['dea']), b['dif'], b['dea'])
        if (series['status'] != 'VERIFIED' or len(bars) < 32 or b['trading_day'] != day
                or tape.DT(b['bar_end']) != at or cross.cross != 'GOLDEN' or f'{cross.height:.3f}' != height):
            raise ValueError('REVIEW15_GEOMETRY')
        cards.append(dict(code=key, contract=contract, day=day, at=at, height=cross.height,
                          close=D(b['close']), prefix_sha256=examples.payload_hash(bars),
                          image=examples._chart(bars[-32:], cross)))
    return cards


def five_comparison():
    """A32 diagnostics only. Disagreeing averages and a separate both-above example."""
    data = tape.load()
    cases = []
    for stamp, upper_end in (('2025-03-07T21:25', '2025-03-07T21:15'), ('2025-03-26T09:15', '2025-03-25T23:00')):
        at, expected = (tape.DT(s + ':00+08:00') for s in (stamp, upper_end))
        segment, fast = examples._series(data, 'JM2505', '5m', at)
        _, slow = examples._series(data, 'JM2505', '15m', at)
        (p, p_in), (m, m_in) = list(tape._frames(segment, fast, through=at))[-2:]
        upper = [bar for bar, owned in tape._frames(segment, slow, through=at) if owned and bar.known < at][-1]
        kernel = tape.old.SubingThs15mKernel(frequency='15m')
        state, point = kernel.initial_state(), None
        for row in slow['rows']:
            if tape.DT(row[0]) > upper.end:
                break
            state, point = kernel.step(state, float(row[5]), bar_end=row[0])
        cross = tape.cross_point((p.dif, p.dea), m.dif, m.dea)
        if (not p_in or not m_in or m.end != at or m.previous_end != p.end or p.known >= at
                or m.average >= p.average or cross.cross != 'DEATH' or upper.end != expected
                or not point or not point.ready or not point.valid or not upper.end <= upper.known < m.end):
            raise ValueError('REVIEW15_CLOCK')
        cases.append(dict(end=m.end.astimezone(examples.charts.TZ), cross=cross.height,
                          previous=upper.end.astimezone(examples.charts.TZ), close=upper.close,
                          ema=D(str(point.ema21)), sma=upper.average))
    a, b = cases
    if not a['ema'] < a['close'] < a['sma'] or b['close'] <= max(b['ema'], b['sma']):
        raise ValueError('REVIEW15_AVERAGES')
    return cases


def previous_image():
    # Reuse the already answered chart, without any later line or today's pending answer.
    key, = owner.follow.ANSWERS
    item = owner.follow.ANSWERS[key][3]
    folder = owner.follow.OUTPUT / key / 'public'
    receipt = json.loads(owner.intake.read(folder / '0004.receipt.json', item.rendered))
    body = owner.intake.read(folder / '0004.html', receipt['page']).decode()
    if receipt['seal'] != item.seal or '2026-04-14 10:15' not in body:
        raise ValueError('REVIEW15_PREVIOUS')
    image, = re.findall(r'<img src="(data:image/[^"]+)"', body)
    return image


def range_charts():
    frames = archive._archive()[3]['15m']
    images = []
    for stamp, expected in (('2025-12-24T10:00', '-0.424'), ('2025-12-22T11:30', '-1.857')):
        at = tape.DT(stamp + ':00+08:00')
        rows = [row for end, row in frames.items() if end <= at][-32:]
        a, b = rows[-2:]
        point = tape.cross_point((a['dif'], a['dea']), b['dif'], b['dea'])
        if (len(rows) != 32 or tape.DT(b['bar_end']) != at or point.cross != 'GOLDEN'
                or f'{point.height:.3f}' != expected):
            raise ValueError('REVIEW15_OPENING_RANGE_EXAMPLE')
        visible = [dict(r, ema21=r['ema'], histogram=2 * (D(str(r['dif'])) - D(str(r['dea'])))) for r in rows]
        images.append(examples._chart(visible, point))
    return images


def build():
    blind = form._blind(3, SEAL, RECEIPT)
    if '2026-04-15 11:00' not in blind or '多仓 4 手' not in blind or '15m 管理' not in blind:
        raise ValueError('REVIEW15_HOLDING')
    blind += ('<p>上一根 10:45 你选择继续持有。这根完成后如何处理？如有减仓，请写手数和原因。</p>'
              + form.owner.review._select('持仓操作', ('继续持有', '减 1 手', '减 2 手', '全部清仓', '其他，见备注'))
              + '<textarea aria-label="持仓原因" rows="2" placeholder="可仅填文字。若收破前低，请注明次数。"></textarea>'
              '<label><input id="seen" type="checkbox"> 我已看过这根之后的走势或模型答案</label>')
    one, two = range_charts()
    p18 = form._question(
        'P18', '在开盘区间内多久算无力',
        '两张都是焦煤 JM2605 的 15 分钟金叉。假设其他开仓条件都已满足。图一 12 月 24 日 10:00，'
        '区间 1107–1126，收 1121.5。区间确定后已经过 165 个交易分钟。'
        '图二 12 月 22 日 11:30，区间 1082.5–1122，收 1106，已经过 240 个交易分钟。'
        '两例期间均没有 1 分钟收盘越界。你分别会开多还是等？请备注从什么时候算无力，按几根线或多久。',
        ('两张都等', '两张都开多', '图一开多，图二等', '图一等，图二开多', '还要看形态，见备注'), one)
    p18 = p18.replace('<img ', '<h3>图一　12 月 24 日 10:00　已过 165 个交易分钟</h3><img ', 1).replace(
        '<select', f'<h3>图二　12 月 22 日 11:30　已过 240 个交易分钟</h3><img alt="图二 12 月 22 日 11:30" src="{two}"><select', 1)
    b19 = form._question(
        'B19', '收在均线下方约 0.085 点，怎样认定贴线',
        '这是已答的 4 月 14 日 10:15。收 1063，EMA21 为 1063.085。你当时按贴线减 1 手，'
        '下一根仍在线下就清。以后碰到相似的图，按什么条件区分贴线与有效跌破？若有距离，请备注数量。',
        ('逐图判断，暂不设数值', '按最小变动价位，见备注', '按收盘与均线的点差，见备注',
         '统一严格按收盘跌破执行，原个案保留'), previous_image())
    lines = ''.join(f"{x['end']:%m/%d %H:%M} 死叉，上一根已完成的 15 分钟线截至 {x['previous']:%m/%d %H:%M}，"
                    f"收 {x['close']:.1f}，EMA21 为 {x['ema']:.2f}，SMA21 为 {x['sma']:.2f}。" for x in five_comparison())
    a32 = form._question('A32', '5 分钟开空，看哪条上级均线', '假设 JM2505 两次 5 分钟开空的其他条件都满足。'
                        + lines + '按哪条上级限制来处理？',
                        ('看 15 分钟 EMA21，两次都拦', '看 15 分钟 SMA21，只拦第二次', '不加上级限制', '不做 5 分钟'))
    p17 = form._question('P17', '开盘区间按哪档收盘认定越界',
                        '焦煤 1 月 22 日夜盘，首 15 分钟为 1126.5–1135.5。1 分钟在 21:20 收 1125，先往下出界。'
                        '15 和 30 分钟在 22:30 收 1138.5，首次往上出界。60 分钟到次日 10:00 才首次出界。你认哪档？',
                        ('1 分钟', '15 分钟', '30 分钟', '60 分钟', '随当前信号周期', '其他，见备注'))
    axis = ''.join(form._question(
        x['code'], f"焦煤 {x['contract']} · 15 分钟金叉",
        f"{x['at']:%Y-%m-%d %H:%M}，交易日 {x['day']}。收 {x['close']:.1f}，交点 {x['height']:+.3f}。"
        '只判断这一张图的交点距离，不判断开仓。',
        ('算近零', '偏远', '这张难判断'), x['image']) for x in boundary_cards())
    return form.compose(batch='15', step='03', name='第三根持仓', clock='11:00', seal=SEAL, receipt=RECEIPT,
                        form=blind, cross=p17+p18, fields=b19+a32, chart_title='开盘区间 · 哪档收盘算突破、多久算无力',
                        rule_title='均线 · 贴线如何退出、5 分钟开空限制', extra=axis).replace(
                            '请按每张图的管理周期判断，交点由紫圈标出。'.encode(),
                            '这四项上次留空。可以只选确定的项，或直接在备注里写判断。'.encode()).replace(
                                b'<details>', b'<details open>').replace(
                                    b'<div class="grid">', b'<div>')


if __name__ == '__main__':
    content = build()
    PAGE.parent.mkdir(exist_ok=True, parents=True)
    if not PAGE.exists():
        form.publish(PAGE, content)
    if PAGE.read_bytes() != content:
        raise ValueError('REVIEW15_CHANGED')
    print(sha256(content).hexdigest(), PAGE)
