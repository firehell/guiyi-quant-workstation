"""One local comparison of the same thirteen quarters. No external requests."""
from decimal import Decimal as D
from hashlib import sha256
import json

from scripts.research import subing_adaptive_filter61 as f
from scripts.research import subing_adaptive_timing61 as timing
from scripts.research.subing_adaptive_report56 import amount

OUTPUT = f.OUTPUT.parent
NARROW = 'cc264fa867efafe8aa3e693cae5c9ad7b212c8ae80b675d4c1e577fa321235b3'
DELAY = 'c398cdfd6a8c8587d1aa9d129665a2122aba5ec5270b0446da2707c8f7426a48'
BOUNDARY = '766558cba268da77f72bb458b908cec6b00ffbcd3317cddd34716aa34a838779'
NAMES = ('中位数基准','箱内等待','箱内且缩量等待','限同场次 · 首分钟','限同场次 · 延后一分钟')
LABELS = ('原费率 · 一跳','原费率 · 两跳','1.5 倍费率 · 两跳','双倍费率 · 三跳')


def account(folder,digest,ref,ends,control=None):
    data = f.h.d.read(folder/'accounts',digest)
    check = f.check
    dates = [x['day'] for x in data['daily']]
    check(len(dates)==783 and dates==sorted(set(dates)) and data['terms']==ref['terms'] and
          len(data['signal_decisions'])==1379 and data['factors']==ref['factors'], 'VIEW_CLOCK')
    values = [x['net'] for x in f.h.c.quarterly(data,ends)]
    net = sum(values)
    cash = sum(D(x['gross'])-D(x['fee']) for x in data['fills'])
    last = data['daily'][-1]
    check(D(last['cash'])==cash+1_000_000 and D(last['equity'])==net+1_000_000, 'VIEW_CASH')
    label = ('../../subing-adaptive-60/history' if folder==f.h.OUTPUT else '../'+folder.name)
    delta = [x-y for x,y in zip(values,control,strict=True)] if control is not None else [D(0)]*13
    return dict(net=amount(net),cash=amount(cash),floating=amount(net-cash),closed=len(data['closed']),
                winnerless=amount(net-max(D(x['net']) for x in data['closed'])),
                diff=amount(sum(delta)),quarters=[amount(x) for x in values],delta=[amount(x) for x in delta],
                link=label+'/accounts/'+digest+'.json',lots=data['ending_lots'],profit=sum(x>0 for x in values))


def comparison():
    full = f.h.d.read(f.OUTPUT,f.MAIN)
    limited = f.h.d.read(f.OUTPUT,NARROW)
    delay = f.h.d.read(timing.OUTPUT,DELAY)
    f.check(full['protocol']==f.PLAN and limited['protocol']==f.NARROW and limited['main']==f.MAIN and
            delay['protocol']==timing.PLAN and delay['sources']==[f.h.SUMMARY,f.STRESS], 'VIEW_SOURCE')
    cutoff = f.h.d.read(OUTPUT/'boundary',BOUNDARY)
    f.check(cutoff['parent']==DELAY,'VIEW_TIMING')
    parents = f.controls()
    ends = [q['end'] for q in parents['base']['quarters']]
    grid = []
    for i,cost in enumerate(f.CASES):
        parent = parents[cost]['account']
        ref = f.h.d.read(f.h.OUTPUT/'accounts',parent)
        base = [x['net'] for x in f.h.c.quarterly(ref,ends)]
        rows = [account(f.h.OUTPUT,parent,ref,ends)]
        for source in (full,limited):
            row, = (result for result in source['results'] if result['cost']==cost)
            current = account(f.OUTPUT,row['account'],ref,ends,base)
            f.check(row['parent']==parent and current['diff']==amount(row['delta']), 'VIEW_FILTER')
            rows.append(current)
        if i<2:
            delayed = delay['candidates'][str(i+1)]
            f.check(delayed['parent']==parent, 'VIEW_DELAY')
            pair = cutoff['results'][str(i+1)]
            boundary = pair['boundary']
            f.check(pair['original']==parent and pair['delayed']==delayed['account'] and
                    sum(map(D,pair['delta']))==D(delayed['delta']), 'VIEW_BRIDGE')
            bound = f.h.d.read(OUTPUT/'boundary/accounts',boundary)
            f.check(bound['parent']==parent, 'VIEW_BOUNDARY')
            rows.append(account(OUTPUT/'boundary',boundary,ref,ends,base))
            rows.append(account(timing.OUTPUT,delayed['account'],ref,ends,base))
            rows[-1]['impact'] = list(map(amount,pair['delta']))
        grid.append(rows)
    return grid


def build():
    payload = json.dumps([comparison(),NAMES,LABELS],ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')
    return TEMPLATE.replace('@DATA@',payload)


TEMPLATE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>焦煤 · 震荡与时机</title>
<style>
*{box-sizing:border-box}body{background:#f3f5f3;color:#163635;margin:0;font:15px/1.65 system-ui}
main{max-width:1130px;margin:auto;padding:3vw}header{display:flex;gap:10px;justify-content:space-between;align-items:center;flex-wrap:wrap}
h1{font-size:clamp(24px,3vw,36px);margin:6px 0}h2{font-size:19px;margin:0}p,footer{color:#50635e}
section{background:white;padding:clamp(12px,2vw,24px);border-radius:18px;margin:18px 0}
select{color:white;background:#174a49;padding:10px;border:0;border-radius:8px;font:inherit;max-width:100%}
.scroll{overflow:auto}table{white-space:nowrap;width:100%;font-size:14px;border-collapse:collapse;font-variant-numeric:tabular-nums}
td,th{text-align:right;border-bottom:1px solid #d9e8e5;padding:9px 10px}th{font-weight:500}
th:first-child,td:first-child{text-align:left}small,a{color:#00685e}#focus{font-size:17px;font-weight:650}
.gain{color:#066b5f}.loss{color:#a73c25}#bars{display:grid;gap:5px;font-variant-numeric:tabular-nums}
.q{display:grid;grid-template-columns:64px 1fr 102px;gap:6px;align-items:center;font-size:14px}
.track{background:linear-gradient(to right,#f4f7f5 49.7%,#b1c9c1 49.7% 50.3%,#f4f7f5 50.3%);height:16px;position:relative}
.track i{position:absolute;top:2px;height:12px;border-radius:3px;background:#00796c}.track i.loss{background:#b04731}
.q span:last-child{text-align:right}footer{margin-bottom:20px}
</style><main><small>苏冰研究　/　第 61 批　/　JM 15 分钟</small>
<header><h1>震荡时要不要等，成交要不要晚一分钟</h1><select id="cost" aria-label="成本"></select></header>
<p>2023-01-03 至 2026-03-31 · 783 个交易日 · 每组 100 万元 · 已见历史开发回放 · 单位元</p>
<section><h2>同一成本下的十三季结算</h2><p id="focus"></p>
<div class="scroll" id="books"></div>
<p id="effect"></p><p>净额含未平仓的结算浮动。已实现包含部分退出和已扣费用。“扣去最大赢家”只从净额静态扣除最大已平盈利。时机实验仅覆盖原费率两档。</p></section>
<section><header><h2>各季比原基准多赚或少赚多少</h2><select id="method" aria-label="方案"></select></header>
<p id="trend"></p><div id="bars"></div></section>
<section><h2>如何读这组比较</h2>
<p>箱内等待使用已确认的 30 分钟区间。箱内且缩量等待只在本根 15 分钟手数低于前根时拦下，来自已答案例的追加推断。两项分别与基准比较。</p>
<p>限同场次要求信号与两次候选分钟都在同一交易场次内。两条限时方案各只报价一次。对比二者，可在相同场次要求下查看进场时点及后续持仓变化。</p>
</section><footer>以上方案分开运行。没有合并调参，未使用未答盲验或保留期。　<a href="../../../docs/research/subing-adaptive-filter61.md">箱体研究</a>　<a href="../../../docs/research/subing-adaptive-boundary61.md">时机分解</a></footer></main>
<script>
const [data,names,costs]=@DATA@, el=id=>document.getElementById(id);
const options=(arr,from)=>arr.map((t,i)=>'<option value="'+(i+from)+'">'+t+'</option>').join('');
el('cost').innerHTML=options(costs,0);
function plot(){
 const i=+el('method').value,r=data[+el('cost').value][i],v=r.delta.map(x=>Number(x.replaceAll(',',''))),m=Math.max(...v.map(Math.abs),1);
 el('trend').textContent='共改善 '+v.filter(x=>x>0).length+' 季，持平 '+v.filter(x=>x===0).length+' 季，下降 '+v.filter(x=>x<0).length+' 季。全段差额 '+r.diff+' 元。';
 el('bars').innerHTML=v.map((x,k)=>{const w=Math.abs(x)*50/m,c=x<0?'loss':x>0?'gain':'';
 return '<div class="q"><span>'+(2023+Math.floor(k/4))+' Q'+(k%4+1)+'</span><div class="track"><i class="'+c+'" style="left:'+(x<0?50-w:50)+'%;width:'+w+'%"></i></div><span class="'+c+'">'+r.delta[k]+'</span></div>'}).join('')
}
function render(){
 const rows=data[+el('cost').value],n=+el('method').value;
 el('focus').textContent='基准 '+rows[0].net+' 元　·　箱内等待 '+rows[1].net+' 元　·　箱内且缩量等待 '+rows[2].net+' 元';
 el('effect').textContent=rows.length===5?'仅增加同场次限制，变化 '+rows[4].impact[0]+' 元。在此基础上延后一分钟，另变化 '+rows[4].impact[1]+' 元。':'';
 el('books').innerHTML='<table><thead><tr>'+['方案','结算净额','相对基准','已实现','余仓浮动','余仓手数','已平笔数','盈利季数','扣去最大赢家','证据'].map(h=>'<th>'+h+'</th>').join('')+'</tr></thead><tbody>'+rows.map((r,i)=>'<tr>'+[names[i],r.net,r.diff,r.cash,r.floating,r.lots,r.closed,r.profit+' / 13',''+r.winnerless,'<a href="'+r.link+'">账本</a>'].map(t=>'<td>'+t+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
 el('method').innerHTML=options(names.slice(1,rows.length),1);el('method').value=n>0&&n<rows.length?n:2;plot()
}
el('cost').onchange=render;el('method').onchange=plot;render();
</script></html>"""


def save():
    raw = build().encode()
    path = f.OUTPUT/(sha256(raw).hexdigest()+'.html')
    if not path.exists():
        path.write_bytes(raw)
    f.check(path.read_bytes()==raw,'VIEW')
    return path


if __name__=='__main__':
    print(save())
