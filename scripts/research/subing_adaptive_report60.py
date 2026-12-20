"""Daily equity, calendar segments, and cost sensitivity on two explicit horizons."""
from decimal import Decimal as D
from hashlib import sha256
import json

from scripts.research import subing_adaptive_history60 as h
from scripts.research import subing_adaptive_friction60 as grid
from scripts.research.subing_adaptive_report56 import amount

STRESS = '4323358e8218d51e030b81ebcf8529233eb099cbc942a99a5b7534e17402ff65'


def build():
    table = h.d.read(h.OUTPUT,h.SUMMARY)
    stress = h.d.read(h.OUTPUT,STRESS)
    matrix = h.d.read(grid.OUTPUT,h.GRID)
    h.check(table['protocol']==h.PLAN and matrix['protocol']==grid.PLAN and stress['protocol']==h.ADDITION and
            (stress['source'],stress['grid'])==(h.SUMMARY,h.GRID), 'REPORT')
    series, days = [], []
    for g in [*table['groups'],dict(stress,arm='rank59',cost='two')]:
        r = h.d.read(h.OUTPUT/'accounts',g['account'])
        calendar = [x['day'] for x in r['daily']]
        line = [str(D(x['equity'])-1_000_000) for x in r['daily']]
        h.check((not days or days==calendar) and len(calendar)==783 and D(line[299])==D(g['bridge']['early'])
                and D(line[-1])==D(g['net'])==D(g['realized'])+D(g['floating']), 'REPORT_DAYS')
        days = calendar
        series.append(dict(name='前 20 次 · Q75' if g['arm']=='Q' else '全前缀 · 中位数',
                           cost=g['cost'], line=line, account=g['account'],
                           data=[amount(g['bridge'][k]) for k in ('early','late')]+
                                [amount(g[k]) for k in ('net','realized','floating')]+
                                [amount(D(g['relative_dd'])*100)+'%',g['closed']['closed']]))
    cells = []
    for rate,_ in grid.COSTS:
        columns = []
        for _,tick in grid.COSTS:
            x = matrix['cells'][grid.key(rate,tick)]
            path = '../../subing-adaptive-59/account/' if (rate,tick) in grid.DIAGONAL else '../friction/'
            folder = h.acc.OUTPUT if (rate,tick) in grid.DIAGONAL else grid.OUTPUT
            a = h.d.read(folder/'accounts',x['account'])
            h.check(len(a['daily'])==483 and a['settled_net']==x['net'], 'GRID')
            columns.append(f'<td><a href="{path}accounts/{x["account"]}.json">{amount(x["net"])}</a></td>')
        cells.append(f'<tr><th>{rate} 倍</th>{"".join(columns)}</tr>')
    examples = []
    for win,miss in zip(matrix['cells']['base']['winners'],matrix['cells']['fee1_tick2']['winners'],strict=True):
        q = miss['quote']
        h.check(win['anchor']==miss['anchor'] and win['filled'] and not miss['filled']
                and q['issue']=='SLIPPAGE_OUTSIDE_BAR' and D(q['prior'])==D(q['high'])<D(q['price']), 'WINNER')
        examples.append(f'<li>{win["anchor"][0]}　{q["at"][:10]}　一跳报价 {amount(q["prior"])} 恰好到分钟最高价，'
                        f'两跳报价 {amount(q["price"])} 超出区间。原档该笔净赚 {amount(win["cash"])} 元。</li>')
    payload = json.dumps([days,series],ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')
    return (TEMPLATE.replace('@DATA@',payload).replace('@GRID@',''.join(cells)).replace('@CASES@',''.join(examples))
            .replace('@SUMMARY@',h.SUMMARY).replace('@EXTRA@',STRESS).replace('@COST@',h.GRID))


TEMPLATE = """<!doctype html><html lang="zh-CN"><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>焦煤 15 分钟 · 十三季回放</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#eff3f5;color:#172f42;font:15px/1.65 system-ui}
main{max-width:1160px;margin:auto;padding:3vw}header{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap}
h1{margin:6px 0;font-size:clamp(23px,3vw,36px)}a,small{color:#006859}p,footer{color:#425969}
section{background:white;border-radius:16px;padding:clamp(14px,2vw,24px);margin:18px 0}
h2{font-size:19px;margin:0 0 10px}select{background:#173951;color:white;border:0;border-radius:8px;padding:10px;font:inherit}
.scroll{overflow:auto}table{font-variant-numeric:tabular-nums;white-space:nowrap;border-collapse:collapse;width:100%;font-size:14px}
td,th{text-align:right;padding:10px 8px;border-bottom:1px solid #dbe5e7}td:first-child,th:first-child{text-align:left}
th{font-weight:500;color:#48605c}button{border:0;background:transparent;font:inherit;cursor:pointer;color:inherit}
.active{background:#e2f4ee;font-weight:650}svg{width:100%;display:block;min-width:630px}
#day{width:100%;accent-color:#04705f}#label{font-weight:650}
</style><main><small>苏冰 Candidate　/　焦煤 15 分钟　/　第 60 批</small>
<header><h1>更早的行情拉低了累计收益</h1><select aria-label="十三季成本档" id="cost">
<option value="base">原费率 · 一跳</option><option value="two">原费率 · 两跳（追加）</option>
<option value="medium">1.5 倍费率 · 两跳</option><option value="high">双倍费率 · 三跳</option></select></header>
<p>2023-01-03 至 2026-03-31 · 783 个交易日 · 各组起始 100 万元 · 历史开发模拟 · 单位为元</p>
<section><h2>十三季连续日结净额</h2><div class="scroll"><svg viewBox="0 0 960 288" aria-label="两组候选的累计净额"></svg></div>
<input type="range" aria-label="交易日" id="day" min="0" max="782" value="782"><div id="label"></div>
<p>拖动日期，点击方案名切换曲线。竖虚线为前五季结束，资金连续结转。追加档只检验中位数。</p>
<div class="scroll" id="main"></div>
<p>净额含末仓按结算价计的浮动。已实现包含未平轮次的成交费用和部分退出。最大回撤逐分钟盯市。</p></section>
<section><h2>只看后八季 · 中位数方案的九组成本</h2>
<p>固定 2024 年二季度至 2026 年一季度。逐组重放，点击金额可查看成交与结算。此表独立于上方选项。</p>
<div class="scroll"><table><thead><tr><th>费率</th><th>一跳</th><th>两跳</th><th>三跳</th></tr></thead>
<tbody>@GRID@</tbody></table></div><ul>@CASES@</ul></section>
<footer>已见历史的诊断。没有使用保留期，也没有据此改写原版。　
<a href="@SUMMARY@.json">十三季数据</a>　<a href="@EXTRA@.json">追加验证</a>　<a href="../friction/@COST@.json">成本分解</a></footer></main>
<script>
const [dates,all]=@DATA@,el=id=>document.getElementById(id),svg=document.querySelector('svg');
let active=1,rows;
function draw(){
 const lines=rows.map(r=>r.line.map(Number)),values=lines.flat(),hi=Math.ceil(Math.max(...values,0)/10000)*10000,
 lo=Math.floor(Math.min(...values,0)/10000)*10000,x=i=>92+i*845/782,y=v=>20+222*(hi-v)/(hi-lo),t=+el('day').value;
 svg.innerHTML=[...new Set([lo,0,hi])].map(v=>'<path d="M90 '+y(v)+' H938" stroke="#c9d8db"/><text x="2" y="'+(y(v)+5)+'" font-size="14">'+v.toLocaleString()+'</text>').join('')+
 [0,149,299,480,630,782].map(i=>'<text x="'+x(i)+'" text-anchor="'+(i===782?'end':'middle')+'" y="270" font-size="14">'+dates[i]+'</text>').join('')+
 '<path d="M'+x(299)+' 12V244" stroke="#a97935" stroke-dasharray="6 4"/>'+
 lines.map((line,i)=>'<polyline stroke="'+(i===active?'#007569':'#7893b7')+'" fill="none" stroke-width="'+(i===active?2.6:1.4)+'" points="'+line.map((v,j)=>x(j)+','+y(v)).join(' ')+'"/>').join('')+
 '<circle fill="#c65220" cx="'+x(t)+'" cy="'+y(lines[active][t])+'" r="5"/>';
 el('label').textContent=dates[t]+'　'+rows[active].name+'　'+lines[active][t].toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})+' 元';
}
function render(){
 rows=all.filter(r=>r.cost===el('cost').value);active=Math.min(rows.length-1,active);
 el('main').innerHTML='<table><thead><tr>'+['方案','前五季','后八季','全段净额','已实现','末仓浮动','最大回撤','已平笔数','原件'].map(h=>'<th>'+h+'</th>').join('')+'</tr></thead><tbody>'+rows.map((r,i)=>'<tr class="'+(i===active?'active':'')+'"><td><button data-i="'+i+'">'+r.name+'</button></td>'+r.data.map(v=>'<td>'+v+'</td>').join('')+'<td><a href="accounts/'+r.account+'.json">账本</a></td></tr>').join('')+'</tbody></table>';draw()
}
el('cost').onchange=()=>{active=1;render()};el('day').oninput=draw;
document.onclick=e=>{if(e.target.dataset.i!==undefined){active=+e.target.dataset.i;render()}};render();
</script></html>"""


def save():
    raw = build().encode()
    path = h.OUTPUT/(sha256(raw).hexdigest()+'.html')
    if not path.exists():
        path.write_bytes(raw)
    h.check(path.read_bytes()==raw,'HTML')
    return path


if __name__ == '__main__':
    print(save())
