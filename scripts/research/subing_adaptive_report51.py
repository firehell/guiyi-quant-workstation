"""Build a static, offline comparison from the pinned eight-fold replay."""
from decimal import Decimal as D
from statistics import mean, median

from scripts.research import subing_adaptive_walk51 as w

f = w.f
table, cash = f.matched.table, f.matched.cash
MATRIX = 'af13b96c6cbd72a93fddf7a738b9d3ab793855ca49ecb95e693e4f94e2b77573'
ARMS = {'ref':'同约参照','A':'跨月学习'}
PROFILES = f.matched.COST
BLOCKERS = {'DAYS_BELOW_60':'不足 60 日','CLOSED_BELOW_30':'不足 30 笔','POSITION_OR_ORDER_AT_END':'有余仓或挂单'}


def pooled(cases):
    nets = [D(r['net']) for r in cases]
    trades = sum(r['closed']['closed'] for r in cases)
    total = sum(D(r['closed']['total']) for r in cases)
    return [sum(x>0 for x in nets),cash(mean(nets)),cash(median(nets)),trades,
            cash(total/D(trades)) if trades else '—',sum(not r['sample_blockers'] for r in cases)]


def bar(value, limit, tag):
    side = 'loss' if value < 0 else 'gain'
    width = abs(value)/limit*50
    return f'<div class="line"><span>{tag}</span><div class="track"><i class="{side}" style="width:{width:.3f}%"></i></div><b>{cash(value)}</b></div>'


def render():
    body = f.matched.read(w.OUTPUT, MATRIX)
    data = body['results']
    w.check(body['protocol']==w.PLAN and body['version']==w.VERSION and len(data)==8,'DESIGN')
    out = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>焦煤 · 八季滚动回放</title>
<style>
*{box-sizing:border-box}body{background:#f3f6f5;color:#132f39;font:16px/1.65 system-ui;margin:auto;max-width:1080px;padding:3%}
h1{font-size:clamp(25px,4vw,39px);line-height:1.25;margin:.5em 0}
h2{font-size:21px}section{background:white;margin:20px 0;padding:3%;border-radius:14px}
.scroll{overflow:auto}table{font-variant-numeric:tabular-nums;width:100%;white-space:nowrap;border-collapse:collapse}
th,td{text-align:right;padding:7px 11px;border-bottom:1px solid #d9e3df;font-size:14px}
th{background:#eaf1f0}td:first-child,th:first-child{text-align:left}
summary,a{color:#006659;font-weight:600;cursor:pointer}details{padding:15px 0;border-bottom:1px solid #def}
a{margin:4px 12px 4px 0;display:inline-block;font-size:14px}small{font-weight:600;color:#635749}
.line{display:grid;grid-template-columns:6.5em 1fr 6.4em;gap:5px;align-items:center;font:14px/1.65 system-ui}
.line b{text-align:right;font-variant-numeric:tabular-nums}.line:nth-child(even){padding-bottom:8px}
.track{height:14px;background:#f5f7f7;position:relative}.track:after{position:absolute;left:50%;height:100%;content:'';border-left:1px solid #a4b9b3}
i{position:absolute;height:100%}.loss{right:50%;background:#bb573c}.gain{left:50%;background:#008373}
@media(max-width:600px){.line{font-size:12px}summary{font-size:15px}}
</style><body><small>苏冰 · 焦煤 15 分钟　/　2024 Q2 至 2026 Q1</small>
<h1>八季回放中，持仓浮盈改变了结论</h1>
<p>两组原成本均有 78 笔已平交易，扣费后平均每笔均亏损。参照组 2024 年三季度账面增加 27,629.20 元，
其中仍持有 4 手多单，按结算价浮盈 35,400 元。同期已实现损益含费用为 −7,770.80 元。</p>
<section><h2>原成本 · 各季结算净额</h2>
<p>每季从 100 万元空仓开始，金额单位元。各季独立，不拼接成年收益。对每个季度，先用前 12 个月，再测试后 3 个月。
同约参照用过去 20 次交叉，跨月学习用此前已结束的其他实月交叉。其他条件相同。</p><div>"""
    order = [data[str(i)] for i in w.FOLDS]
    limit = max(D(1),*(abs(D(r['groups'][a]['base']['net'])) for r in order for a in ARMS))
    summary, pending, details = [], [], ''
    for cost, price in PROFILES.items():
        for a, label in ARMS.items():
            cases = [q['groups'][a][cost] for q in order]
            summary.append((label, price, *pooled(cases)))
    for n, row in zip(w.FOLDS,order,strict=True):
        first = w.tapes.WINDOWS[n][1]
        quarter = f'{first.year}Q{(first.month-1)//3+1}'
        rows, links = [], []
        for a, label in ARMS.items():
            group = row['groups'][a]
            out += bar(D(group['base']['net']),limit,quarter+('  参照' if a=='ref' else '  跨月'))
            for cost, price in PROFILES.items():
                r = group[cost]
                key = r['account']
                account = f.matched.read(w.OUTPUT/'accounts',key)
                w.check((account['fold'],account['costs'],account['arm'])==(n,cost,a)
                        and account['settled_net']==r['net'] and w.blockers(r)==r['sample_blockers'],'LINK')
                rows.append([label, price, *[cash(D(r[k])) for k in ('net','close','fees','drawdown')],
                             r['closed']['closed'],cash(D(r['closed']['expected_net'])) if r['closed']['closed'] else '—',
                             '、'.join(BLOCKERS[k] for k in r['sample_blockers']) or '样本量满足'])
                links.append(f'<a href="accounts/{key}.json">{label} · {price}</a>')
                if not r['complete']:
                    pending.append([quarter,label,price,r['lots'],r['pending'],
                                    *[cash(D(r[k])) for k in ('realized','floating','net','close')]])
        details += f'<details><summary>{quarter}　{row["since"]} 至 {row["through"]}　{r["days"]} 日</summary>'
        details += table(['方法','成本','结算净额','收盘净额','手续费','分钟回撤','已平笔数','每笔均值','证据缺口'],rows)
        details += '<p>按成本档查看每个账户的信号、委托、成交、余仓及日结。</p>'+''.join(links)+'</details>'
    out += '</div></section><section><h2>三档成本 · 每季独立重放</h2>'
    out += table(['方法','成本','盈利季数','季均结算','季结算中位数','已平笔数','已平每笔均值','达标季数'],summary)
    out += """<p>每档按费率倍数和单边不利跳数重新撮合。结算净额包含期末浮动损益，已平每笔均值只取完整交易。
八季各自都不到 30 笔，两组均未达到事先约定的验证样本量。历史行情已用于开发。</p></section>
<section><h2>季末未平仓的账户</h2>"""
    out += table(['季度','方法','成本','余仓','挂单','已实现含费','结算浮盈','结算净额','收盘净额'],pending)
    out += """<p>按实际持仓的实月合约估值。季度结束不补平，下一季独立开局。六次换月时均为空仓，未检验带仓换月成交。</p>
</section><section><h2>逐季账本</h2>"""+details+'</section>'
    return out+f"""<p>使用本地归档条款及历史完成时间代理，历史条款的实际发布时间仍未核实。
结果只反映开发模拟，未改变 Original、运行版本或账户。</p>
<a href="{MATRIX}.json">八季汇总数据</a></body></html>"""


if __name__ == '__main__':
    path = w.OUTPUT/(MATRIX+'.html')
    path.write_text(render(),encoding='utf-8')
    print(path)
