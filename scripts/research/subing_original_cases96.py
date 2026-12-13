"""Local, inspectable view of the frozen 54 already answered comparisons."""
from datetime import timedelta, timezone
from decimal import Decimal as D
import json

from scripts.research import subing_original_replay96 as study

SCORES = 'dbf48d97d1260b22fd27889d7d1f2ab4974d19bb8d756566ff2be033732a4787'
CST = timezone(timedelta(hours=8))


def data():
    m = study.rank
    m.protocol()
    score = m.io.read(m.OUTPUT,SCORES)
    panel = m.io.read(m.OUTPUT/'inputs',study.INPUT)
    m.check(score['inputs']==study.INPUT and score['policy']==m.POLICY and
            score['protocol']==panel['protocol']==m.PLAN and len(score['rows'])==54,'VIEW')
    rows = []
    for r,s in zip(score['rows'],panel['cases'],strict=True):
        m.check(all(r[k]==s[k] for k in ('key','source','decision','rank59')),'VIEW_ROW')
        p = r['decision']
        product,contract,freq,_,stamp,side = r['key']
        h,c = D(p['height']),D(p['close'])
        n = p['count']
        m.check(n>0 and n==p['larger']+p['smaller']+p['other'] and p['required']==m.required(n),'VOTES')
        rows.append(dict(name='/'.join(r['case_ids']),contract=contract,
                         group=f"{product.upper()} {freq} {'金叉' if side=='LONG' else '死叉'} "
                               f"{'正侧' if h>0 else '负侧' if h<0 else '零点'}",
                         stamp=m.at(stamp).astimezone(CST).strftime('%Y-%m-%d %H:%M'),
                         h=f'{h:+.5f}',price=f'{c:f}'.rstrip('0').rstrip('.') if '.' in str(c) else str(c),
                         pct=f'{abs(h)*100/c:.5f}%',votes=[p[k] for k in ('smaller','other','larger')],
                         n=n,needed=p['required'],old=r['rank59'],model=r['verdict'],human=r['human']))
    return rows


def html(rows):
    body = json.dumps(rows,ensure_ascii=False).replace('<',r'\u003c')
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>近零判断 · 54 张历史图的分歧</title><style>
body{font:15px/1.6 system-ui,sans-serif;margin:32px auto;padding:0 18px;max-width:1070px;color:#17364a;background:#f5f7f6;font-variant-numeric:tabular-nums}
h1{font-size:clamp(23px,4vw,34px);margin:.25em 0;line-height:1.35}small,footer{color:#435b70}h2{font-size:18px;margin:0}
article,section{background:white;border:1px solid #dce5e4;padding:18px;border-radius:12px;margin:16px 0}
article{border-left:5px solid #137b71}p{margin:9px 0}.scroll{overflow:auto}table{width:100%;border-collapse:collapse;font-size:14px;white-space:nowrap}
td,th{text-align:right;padding:8px;border-bottom:1px solid #dce5e4}td:first-child,th:first-child{text-align:left}
th{color:#536778;font-weight:500}strong{color:#086d65}.warn{color:#a33016}.hold{color:#695398}
select,button{font:inherit;color:inherit;background:white;border:1px solid #cbd6d9;border-radius:7px;max-width:100%;padding:5px 10px;margin:2px}
button{cursor:pointer}button[aria-pressed=true]{background:#194458;color:white}label{padding-right:10px}
.bar{height:12px;display:flex;min-width:150px;border-radius:4px;overflow:hidden;background:#e4e8eb}
.bar i:first-child,.closer{background:#2872a7}.bar i:last-child,.further{background:#bf702b}
b.key{display:inline-block;height:10px;width:10px;border-radius:3px;margin-left:7px}
@media(max-width:610px){body{padding:0 9px}section,article{padding:12px}}
</style><body><strong>苏冰 · 第 96 批　/　历史校准</strong><h1>交点排在历史最外侧，仍可能算近零</h1>
<p>54 张已答图。人工判近的 41 张中，分组排序判近 21 张、判远 9 张、等待 11 张。人工判远的 13 张中，12 张判远，1 张等待。</p>
<article><h2>焦煤 15 分钟 · 三张正侧金叉</h2>
<p>A33 比此前同组 56 个交点都远，你仍判近。A29 的历史相对排名稍靠内，你判远。A34 与 A29 的交点仅差约 0.018 点，换算成各自收盘价的比例，差异更容易看清。</p>
<div class="scroll" id="example"></div></article>
<section><h2>逐图对照</h2><p><label>范围 <select id="group"></select></label>
<button data-show="all">全部</button><button data-show="miss">判反</button><button data-show="wait">等待</button><button data-show="match">同判</button></p>
<div id="counts"></div>
<p><small>柱内从左到右为相对目标的在先交点数
<b class="key closer"></b> 更近　<b class="key" style="background:#e4e8eb"></b> 相等或不可比　<b class="key further"></b> 更远。颜色长度表示各自占比。</small></p>
<div class="scroll" id="panel"></div></section>
<footer>时间为北京时间。模型按同实月、同周期、同向和同轴侧比较。更远票达到门槛则判本点近，更近票达到门槛则判远。少于 20 个历史点时等待。旧法为第 59 批全方向中位数。此页只比较交点位置，开仓还要核对均线、开盘条件和账户。所有图此前已答，未计入新增盲验。</footer>
<script>
const cases='''+body+''';
const get=id=>document.getElementById(id),group=get('group'),names={NEAR:'近',FAR:'远',UNPROVEN:'等待'};
const safe=x=>String(x).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const tag=r=>r.model===r.human?'match':r.model==='UNPROVEN'?'wait':'miss';
const table=rows=>'<table><thead><tr>'+['图号与实月','交点','收盘','绝对值 / 收盘','更近 · 无票 · 更远','门槛','人工','旧法','分组排序'].map(x=>'<th>'+x+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>
'<tr><td><b>'+safe(r.name)+'</b>　'+safe(r.contract)+'<br><small>'+safe(r.group)+' · '+r.stamp+'</small></td><td>'+r.h+'</td><td>'+r.price+'</td><td>'+r.pct+'</td><td><div class="bar">'+r.votes.map(n=>'<i style="width:'+100*n/r.n+'%"></i>').join('')+'</div>'+r.votes.join(' · ')+'</td><td>'+(r.needed??'样本少')+'</td><td>'+names[r.human]+'</td><td>'+names[r.old]+'</td><td><strong class="'+({miss:'warn',wait:'hold',match:''})[tag(r)]+'">'+names[r.model]+'</strong></td></tr>').join('')+'</tbody></table>';
get('example').innerHTML=table(['A33','A29','A34'].map(n=>cases.find(r=>r.name===n)));
for(const name of ['全部',...new Set(cases.map(r=>r.group).sort())])group.add(new Option(name,name));
let filter='all';
function draw(){
 const all=cases.filter(r=>group.value==='全部'||r.group===group.value),rows=all.filter(r=>filter==='all'||tag(r)===filter);
 for(const b of document.querySelectorAll('button'))b.setAttribute('aria-pressed',String(filter===b.dataset.show));
 get('counts').textContent='当前显示 '+rows.length+' / '+all.length+' 张　·　同判 '+all.filter(r=>tag(r)==='match').length+'　判反 '+all.filter(r=>tag(r)==='miss').length+'　等待 '+all.filter(r=>tag(r)==='wait').length;
 get('panel').innerHTML=rows.length?table(rows):'<p>本组没有符合条件的图。</p>';
}
group.onchange=draw;for(const b of document.querySelectorAll('button'))b.onclick=()=>{filter=b.dataset.show;draw()};draw();
</script></body></html>'''


if __name__=='__main__':
    page = study.rank.OUTPUT/'index.html'
    page.write_text(html(data()),encoding='utf-8')
    print(page)
