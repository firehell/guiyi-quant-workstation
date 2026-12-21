"""One new holding completion and a separate historical calibration form."""
from hashlib import sha256

from scripts.research import subing_original_examples29 as examples
from scripts.research import subing_original_holding29 as holding
from scripts.research import subing_original_review13 as prior

PAGE = prior.owner.intake.ROOT / 'subing-original-evidence-29/public/review-14.html'
SEAL = 'e0f29c1d5968fde41c0beb7c212d9d733e2265c2abe41b323a3541c04ce4643f'
RECEIPT = '7521d17699e73a2863228360f0fae023c6ad6c4701fb3592448a2a0cc0b155cd'
CHOICES = {
    'third': ('全平余 2 手', '减 1 手留 1 手', '继续持有'),
    'long': ('算背离，减 1 手', '算背离，全部清仓', '普通反叉，减 1 手', '继续持有，请备注是否算背离'),
    'geometry': ('算近零', '偏远', '只看这张难判断'),
    'short': ('近零，开空', '近零，观察', '近零，放弃', '偏远，放弃'),
}


def rules():
    return (
        ('P17', '哪个周期收出开盘区间', examples.range_example(),
         ('1 分钟', '15 分钟', '按当前信号周期', '其他，见备注')),
        ('P18', '区间内震荡多久算无力',
         '首 15 分钟区间确定后，若价格一直收在区间内，你从什么时候认定无力？这时若出现同向近零交叉，还会开仓吗？请备注时长或形态。',
         ('区间内先等，收出再看', '仍按原信号开仓', '视形态决定')),
        ('A32', '5 分钟空单的上级限制',
         '15、30、60 分钟开空分别核对 30 分钟、60 分钟、日线，已按你的判断落实。5 分钟开空也要求上一根已完成的 15 分钟收在均线下吗？',
         ('也要看 15 分钟 EMA21', '也要看 15 分钟 SMA21', '不附加上级价格限制', '不做 5 分钟')),
        ('B19', '贴着均线时何时认定失守',
         '4 月 14 日 10:15 收 1063，EMA21 为 1063.085。你当时按贴线减 1 手，下一根仍在线下就清。'
         '若要让程序识别这类情况，按什么标准判断贴线？可写图形或具体距离，不确定就留空。',
         ('只在具体图上判断', '按最小变动价位，请备注几跳', '按收盘与均线的点差，请备注')),
    )


def build():
    form = prior._blind(2, SEAL, RECEIPT)
    if '2026-04-15 10:45' not in form or '多仓 4 手' not in form or '15m 管理' not in form:
        raise ValueError('REVIEW14_WRONG_POSITION')
    form += ('<p>10:15 你选择继续持有。休市后这是下一根完整线。你现在怎么处理？若减仓，请说明手数及触发原因。</p>'
             + prior.owner.review._select('持仓操作', ('继续持有', '减 1 手', '减 2 手', '全部清仓', '其他，见备注'))
             + '<textarea aria-label="持仓原因" rows="2" placeholder="可只填文字。若破前低，请注明是第几次。"></textarea>'
             '<label><input id="seen" type="checkbox"> 我已看过这根之后的走势或模型答案</label>')
    groups = (('long', holding.cross_cards()), ('third', (examples.third_break(),)),
              ('geometry', examples.positive_cards()),
              ('short', examples.short_cards()))
    if [c['code'] for _, cards in groups for c in cards] != ['B17', 'B18', 'B20', 'A28', 'A29', 'A30', 'A31']:
        raise ValueError('REVIEW14_SCOPE')
    cross = ''.join(prior._question(c['code'], c['title'], c['detail'], CHOICES[kind], c['image'])
                    for kind, cards in groups for c in cards)
    fields = ''.join(prior._question(*row) for row in rules())
    return prior.compose(batch='14', step='02', name='第二根持仓', clock='10:45', seal=SEAL, receipt=RECEIPT,
                         form=form, cross=cross, fields=fields, chart_title='七张历史图 · 多单背离、第三次破位、金叉与开空',
                         rule_title='四项规则 · 开盘区间、上级均线和贴线')


if __name__ == '__main__':
    content = build()
    PAGE.parent.mkdir(exist_ok=True, parents=True)
    if not PAGE.exists():
        prior.publish(PAGE, content)
    if PAGE.read_bytes() != content:
        raise ValueError('REVIEW14_CHANGED')
    print(sha256(content).hexdigest(), PAGE)
