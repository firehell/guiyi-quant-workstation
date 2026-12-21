"""Build a portable offline view from the verified account journals, without market access."""
from datetime import timedelta, timezone
from decimal import Decimal as D
import json

from scripts.research import subing_original_replay84 as replay

RESULT = '628c0648bd9980919998d36896da676b659061dae7a7df3420a1d2e09deee1b9'
LABELS = {
    'BASE_ONLY:OPEN_QUOTE':'仅一跳开仓 · 两跳报价受限',
    'SAME_LEG_SCHEDULE':'成交时点与数量均相同',
    'MANAGEMENT_OBLIGATION_CHANGED':'持仓管理义务变化',
    'SAME_OBLIGATION_QUOTE_DELAY':'同一退出义务延迟成交',
    'REPLAY_ONLY:OCCUPIED_OR_SAME_CLOCK':'仅两跳 · 一跳已有仓或同钟变化',
    'BASE_ONLY:OCCUPIED_OR_SAME_CLOCK':'仅一跳 · 两跳已有仓或同钟变化',
    'BASE_ONLY:P7':'仅一跳 · 两跳暂停',
    'REPLAY_ONLY:P7':'仅两跳 · 一跳暂停',
    'NO_OPEN_IN_EITHER':'两档均未开仓',
}


def render():
    replay.protocol()
    report = replay.read(replay.OUTPUT,RESULT)
    books = [replay.paired(replay.chain.PROBE,t)[1] for t in (1,2)]
    rows = []
    for x,y in zip(*(book['daily'] for book in books),strict=True):
        replay.check(x['day']==y['day'] and (not rows or x['day']>rows[-1][0]),'DATE')
        rows.append([x['day'],*[format(D(z['equity'])-1_000_000,'.4f') for z in (x,y)],
                     x['open_quantity'],y['open_quantity']])
    groups = report['bridges']['new_cost']
    replay.check(len(rows)==783 and len(groups['rows'])==341 and
                 D(rows[-1][2])-D(rows[-1][1])==D(groups['net']),'TOTAL')
    paths = []
    for i,color in enumerate(('#007970','#b64828'),1):
        points = ' '.join(f'{idx},{100-D(r[i])/1000:.4f}' for idx,r in enumerate(rows))
        paths.append(f'<polyline points="{points}" stroke="{color}" fill="none" stroke-width="2"/>')
    parts = []
    for group,label in LABELS.items():
        members = [row for row in groups['rows'] if row['group']==group]
        value = groups['groups'][group]
        net = sum(D(x['net']) for x in members)
        replay.check(len(members)==value['count'] and net==D(value['net']),'GROUP')
        items = []
        for row in sorted(members,key=lambda x:-abs(D(x['net']))):
            contract,side,at = row['anchor']
            stamp = replay.AT(at).astimezone(timezone(timedelta(hours=8)))
            direction = {'LONG':'多','SHORT':'空'}[side]
            items.append(f'<tr><td>{stamp:%Y-%m-%d %H:%M}</td><td>{contract} {direction}</td>'
                         f'<td>{D(row["net"]):+,.4f}</td></tr>')
        parts.append(f'<details><summary><b>{net:+,.4f}</b>{label} · {len(items)}</summary>'
                     '<table><tr><th>信号时间（北京）</th><th>合约</th><th>净差（元）</th></tr>'
                     +''.join(items)+'</table></details>')
    return (PAGE.replace('@chart',''.join(paths)).replace('@table',''.join(parts))
            .replace('@rows',json.dumps(rows)).replace('@identity',RESULT))


def build():
    target = replay.OUTPUT/'index.html'
    target.write_text(render(),encoding='utf-8')
    return target


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>苏冰研究 · 焦煤执行成本对照</title>
<style>
body{background:#f2f3ed;color:#172f35;font:16px/1.65 system-ui;margin:4vw auto;max-width:940px;padding:0 4vw;font-variant-numeric:tabular-nums}
article{background:white;padding:3%;border:1px solid #dae2dd;border-radius:13px;margin:18px 0}
h1,h2{line-height:1.35;margin:.3em 0}h1{font-size:clamp(23px,4vw,38px)}h2{font-size:20px}
small,p{color:#495f60}small{overflow-wrap:anywhere}strong{color:#007970}em{color:#b64828;font-style:normal;font-weight:bold}
summary{cursor:pointer;padding:11px 0;border-top:1px solid #dae2dd}summary b{float:right;margin-left:8px}
input,table,svg{width:100%;margin:0}svg{touch-action:pan-y}input{accent-color:#164952}
td,th{padding:5px;text-align:right}td:first-child,th:first-child{text-align:left}tr:nth-child(even){background:#f5f8f7}
@media(max-width:600px){summary b{float:none;display:block}body{font-size:14px}table{font-size:12px}}
</style>
<small>苏冰研究　/　84　·　焦煤 15 分钟　·　2023-01-03 至 2026-03-31</small>
<h1>同一组信号，多一跳会怎样？</h1>
<p>严格 Original 在 1,379 个交点中拒开 726 次、待证 653 次，保持空仓。以下两本独立研究账户均使用 Rank59 近零假设，初始各 100 万元。每条成交腿分别按一跳和两跳不利滑点模拟，费用已扣。</p>
<article><h2>日结累计净损益（元）</h2>
<p>移动指针或拖动滑块逐日查看。虚线为期初资金，纵轴每格 5 万元。</p>
<svg viewBox="-48 0 835 305" role="img" aria-label="两条日结净损益曲线">
<path d="M0 50H782 M0 150H782 M0 200H782 M0 250H782" stroke="#e1e8e6"/>
<path d="M0 100H782" stroke="#799495" stroke-dasharray="5 4"/>
<g fill="#506668" font-size="14"><text x="-44" y="55">+5万</text><text x="-17" y="105">0</text>
<text x="-44" y="155">−5万</text><text x="-48" y="205">−10万</text><text x="-48" y="255">−15万</text>
<text x="0" y="300">2023-01</text><text x="720" y="300">2026-03</text></g>
@chart<path id="line" d="M782 0V280" stroke="#172f35"/></svg>
<input type="range" min="0" max="782" value="782" aria-label="交易日"><div id="day"></div>
<p>期末均剩 3 手空单。一跳净额含 9,180 元浮盈，已平 237 笔合计 −3,329.0448 元。两跳净额含 6,210 元浮盈，已平 195 笔合计 −147,123.2964 元。未平仓交易已实现的部分和费用另计入账户。</p></article>
<article><h2>两跳减一跳　−144,543.5346 元</h2>
<p>展开任一组可核对全部 341 个申请的归属。每行是该信号对应的两本账整笔净差，含余仓结算。分组描述路径差异，各组相互影响，不能单独推算取消某一限制后的收益。</p>
@table</article><small>已开放历史 · 非样本外 · 非实盘　<a href="@identity.json">核对完整计算记录</a></small>
<script>
const rows=@rows, slider=document.querySelector('input'), plot=document.querySelector('svg');
function show(i){
 const [day,a,b,x,y]=rows[i]; slider.value=i;
 document.querySelector('#line').setAttribute('d','M'+i+' 0V280');
 document.querySelector('#day').innerHTML=day+'　<strong>一跳 '+a+'（'+x+' 手）</strong>　<em>两跳 '+b+'（'+y+' 手）</em>';
}
slider.oninput=()=>show(+slider.value);
plot.onpointermove=e=>{
 const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(plot.getScreenCTM().inverse());
 show(Math.max(0,Math.min(782,Math.round(p.x))));
};
show(782);
</script></html>"""


if __name__=='__main__':
    print(build())
