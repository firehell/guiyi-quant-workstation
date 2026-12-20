"""Offline continuous-book comparison. All public numbers come from the pinned audit."""
from decimal import Decimal as D, ROUND_HALF_UP
from hashlib import sha256
from html import escape
import json

from scripts.research import subing_adaptive_continuous56 as replay

SUMMARY = '212cd7ca537afd5a74a10f9118878b61334d280c8b5c68b20270438988d44fb4'
ENTRY = {'ref':'同约半倍','A':'跨月 ATR','Q':'同约上四分位'}
COST = {'base':'原费率 · 1 跳','medium':'1.5 倍费率 · 2 跳','high':'2 倍费率 · 3 跳'}
MODE = {'control':'原管理','short':'空头二破','long':'多头完整链'}


def amount(n):
    return format(D(n).quantize(D('0.01'),rounding=ROUND_HALF_UP),',.2f')


def build():
    data = replay.short.holding53.read(replay.OUTPUT,SUMMARY)
    replay.check(data['protocol']==replay.PLAN and [(g['arm'],g['mode'],g['cost']) for g in data['groups']]
                 ==replay.scope(),'REPORT')
    return render([(g,replay.OUTPUT,'') for g in data['groups']],SUMMARY,DEFAULTS)


def render(series,summary,labels):
    replay.check(labels.keys()==DEFAULTS.keys(),'LABELS')
    template = TEMPLATE
    for key,text in labels.items():
        template = template.replace('@'+key+'@',escape(text))
    records,dates = [],[]
    for g,folder,prefix in series:
        r = replay.short.holding53.read(folder/'accounts',g['account'])
        days = [x['day'] for x in r['daily']]
        replay.check((not dates or dates==days) and len(days)==483 and
                     D(r['daily'][-1]['equity'])==D(g['net'])+1_000_000,'REPORT_DAYS')
        dates = days
        closed = g['closed']
        label = ENTRY[g['arm']]+' · '+(g.get('label') or MODE[g['mode']])
        records.append(dict(name=label,cost=g['cost'],mode=g['mode'],id=prefix+g['account'],
                            line=[str(D(x['equity'])-1_000_000) for x in r['daily']],
                            quarters=[amount(x['net']) for x in g['quarters']],
                            metrics=[amount(g[k]) for k in ('net','realized','floating','drawdown')]+
                                    [closed['closed'],amount(closed['expected_net']),amount(g['without_best'])],
                            extra=[amount(g['close']),g['lots'],g['pending'],amount(g['fees']),
                                   amount(g['best']),g['recoveries'],g['waiting']]))
    payload = json.dumps([records,dates],ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')
    options = ''.join(f'<option value="{k}">{escape(v)}</option>' for k,v in COST.items())
    return template.replace('@DATA@',payload).replace('@SUMMARY@',summary).replace('@COST@',options)


DEFAULTS = {'BATCH': '第 56 批', 'TITLE': '八季连续账户', 'CHART': '同一笔资金跨季运行', 'TIP': '原管理与多头完整链在本次复核中重合。', 'NOTE': '这里的原管理沿用第 51 批研究规则。', 'FOLDER': 'accounts/'}

TEMPLATE = """<!doctype html><html lang="zh-CN"><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>焦煤 · 483 日连续账户</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f5f4;color:#153331;font:15px/1.65 system-ui}
main{max-width:1200px;margin:auto;padding:3vw}header{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap}
h1{margin:6px 0;font-size:clamp(24px,3vw,38px);letter-spacing:-.02em}small,a{color:#006b63}
p,footer{color:#48605c}section{background:white;border-radius:16px;padding:clamp(14px,2vw,26px);margin:18px 0}
h2{font-size:19px;margin:0 0 10px}select{background:#143b39;color:white;border:0;border-radius:8px;padding:12px;font:inherit}
.scroll{overflow:auto}table{font-variant-numeric:tabular-nums;white-space:nowrap;border-collapse:collapse;width:100%;font-size:14px}
td,th{text-align:right;padding:10px 9px;border-bottom:1px solid #e2ebe7}td:first-child,th:first-child{text-align:left}
th{font-weight:500;color:#48605c}summary{cursor:pointer;padding:12px 0;font-weight:600}
button{border:0;background:transparent;font:inherit;cursor:pointer;color:inherit;padding:0}
.active{background:#e6f3f0;font-weight:650}svg{width:100%;display:block;min-width:660px}
.positive{color:#067964}.negative{color:#aa4131}#day{width:100%;accent-color:#09796a}#label{font-weight:600}
#legend{display:flex;gap:13px;flex-wrap:wrap;font-size:13px}footer{padding-bottom:32px}
</style><main><header><div><small>苏冰研究　/　JM 15 分钟　/　@BATCH@</small>
<h1>@TITLE@</h1></div><label>成本档　<select id="cost">@COST@</select></label></header>
<p>2024 年二季度至 2026 年一季度 · 初始 100 万元 · 483 个交易日 · 日结估值 · 金额单位为元</p>
<section><h2>@CHART@</h2><div id="legend"></div><div class="scroll">
<svg viewBox="0 0 960 280" aria-label="按交易日的累计结算净额"></svg></div>
<input id="day" aria-label="选择交易日" type="range" min="0" max="482" value="482"><div id="label"></div>
<p>拖动日期查看当日净额。点击下表的策略名可突出对应曲线。@TIP@</p></section>
<section><h2>结算、已实现与回撤</h2><div class="scroll" id="main"></div>
<p>结算净额包含末仓浮盈亏。已实现含未平轮的成交费用与部分退出。笔均与去掉最大赢家后的总额只统计已平仓轮次。回撤按每个交易分钟盯市。</p>
<details><summary>查看各季度净变化</summary><div class="scroll" id="quarters"></div></details>
<details><summary>查看收盘估值、手续费、等待与原始账本</summary><div class="scroll" id="detail"></div></details></section>
<footer>历史开发模拟 · 各档独立按分钟重新撮合。@NOTE@已见行情和人工校准仍有分歧，不能据此确认样本外有效性。<a href="@SUMMARY@.json">完整对照数据</a></footer></main>
<script>
const [all,dates]=@DATA@, el=id=>document.getElementById(id),chart=document.querySelector('svg');
const colors=['#4374ae','#007768','#987034','#914ba4','#c6512b','#313950','#777'];
let active=1,rows;
function draw(){
 const lines=rows.map(r=>r.line.map(Number)),values=lines.flat(),hi=Math.ceil(Math.max(...values,0)/10000)*10000,
 lo=Math.floor(Math.min(...values,0)/10000)*10000,x=i=>91+i*854/482,y=v=>16+225*(hi-v)/(hi-lo),t=+el('day').value;
 const axis=[...new Set([lo,(lo+hi)/2,0,hi])].filter(v=>v===0||Math.abs(v)>0.09*(hi-lo));
 chart.innerHTML=axis.map(v=>'<path d="M90 '+y(v)+' H945" stroke="'+(v?'#dfebe7':'#91aaa4')+'"/><text x="3" y="'+(y(v)+5)+'" font-size="14">'+v.toLocaleString()+'</text>').join('')+
 [0,120,240,360,482].map(i=>'<text x="'+x(i)+'" text-anchor="'+(i===482?'end':'middle')+'" y="269" font-size="14">'+dates[i]+'</text>').join('')+
 [...lines.keys()].sort((a,b)=>(a===active)-(b===active)).map(i=>'<polyline stroke="'+colors[i]+'" opacity="'+(i===active?1:0.33)+'" fill="none" stroke-width="'+(i===active?2.7:1.3)+'" points="'+lines[i].map((v,j)=>x(j)+','+y(v)).join(' ')+'"/>').join('')+
 '<path stroke="#58706b" stroke-dasharray="4 4" d="M'+x(t)+' 16V241"/><circle fill="'+colors[active]+'" cx="'+x(t)+'" cy="'+y(lines[active][t])+'" r="5"/>';
 el('label').textContent=dates[t]+'　'+rows[active].name+'　'+lines[active][t].toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})+' 元';
}
function table(id,heads,key){
 el(id).innerHTML='<table><thead><tr><th>入场 · 持仓</th>'+heads.map(h=>'<th>'+h+'</th>').join('')+'</tr></thead><tbody>'+
 rows.map((r,i)=>'<tr class="'+(i===active?'active':'')+'"><td>'+(key==='extra'?'<a href="@FOLDER@'+r.id+'.json">'+r.name+'</a>':'<button data-i="'+i+'">'+r.name+'</button>')+'</td>'+r[key].map(v=>'<td class="'+(String(v).startsWith('-')?'negative':'')+'">'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
}
function render(){
 rows=all.filter(r=>r.cost===el('cost').value);
 el('legend').innerHTML=rows.map((r,i)=>'<button style="color:'+colors[i]+'" data-i="'+i+'">● '+r.name+'</button>').join('');
 table('main',['结算净额','已实现','末仓浮动','最大回撤','已平笔数','已平笔均','去最大赢家'],'metrics');
 table('quarters',['24Q2','24Q3','24Q4','25Q1','25Q2','25Q3','25Q4','26Q1'],'quarters');
 table('detail',['收盘净额','末仓手数','挂单','手续费','最大赢家','恢复次数','等待记录'],'extra');draw();
}
el('cost').onchange=()=>{active=1;render()};el('day').oninput=draw;
document.onclick=e=>{if(e.target.dataset.i!==undefined){active=+e.target.dataset.i;render()}};render();
</script></html>"""


def save():
    raw = build().encode()
    path = replay.OUTPUT/(sha256(raw).hexdigest()+'.html')
    if not path.exists():
        path.write_bytes(raw)
    replay.check(path.read_bytes()==raw,'HTML')
    return path


if __name__ == '__main__':
    print(save())
