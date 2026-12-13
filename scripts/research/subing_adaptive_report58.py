"""Rebuild two self-contained, offline views of the pinned batch 58 receipts."""
from hashlib import sha256
import json

from scripts.research import subing_adaptive_profiles58 as p
from scripts.research import subing_adaptive_whipsaw58 as s

PROFILES = '9d54500ca5d10037b47e1c84ef67b5528cfa54b71fdfeb88d4f1d87d5ba88803'
BOOKS = '66d48fa8f7436a376ae8d6709b7273f6bd34efa096be7d16bf7e644412f47226'


def accounts():
    table = s.d.read(s.OUTPUT,BOOKS)
    baseline = s.protocol()
    s.check(table['protocol']==s.PLAN and len(table['results'])==9 and
            {(x['arm'],x['cost']) for x in table['results']}==set(baseline),'REPORT')
    lines = []
    for g in table['results']:
        prior = baseline[g['arm'],g['cost']]
        r = s.d.read(s.OUTPUT/'accounts',g['account'])
        s.check(prior['account']==g['parent']==r['parent'] and r['protocol']==s.PLAN,'REFERENCE')
        quarters = s.c.quarterly(r,[x['end'] for x in prior['quarters']])
        maximum = max(s.D(x['net']) for x in r['closed'])
        lines.append((dict(prior,label='对照'),s.c.OUTPUT,'../../subing-adaptive-56/continuous/accounts/'))
        lines.append((dict(g,label='往返筛选',quarters=quarters,mode='screen',best=maximum),s.OUTPUT,'accounts/'))
    labels = dict(BATCH='第 58 批',TITLE='反复穿均线与首次开仓',CHART='筛选前后的累计结算净额',
                  TIP='每一对都启用空头二破管理。最近六根收盘在均线两侧切换至少两次时，候选等待新开仓。',
                  NOTE='这项假设未识别出 11 月 C01 的震荡，不采用为原版规则。',FOLDER='')
    return s.d.report.render(lines,BOOKS,labels)


def pack(report, read):
    segments = []
    for item in report['segments']:
        digest = item['sha256']
        proof = read(digest)
        s.check(dict(proof['identity'],sha256=digest)==item,'SEGMENT')
        periods = {}
        for f in report['frequencies']:
            group = proof['frequencies'][f]
            last = group['last_valid']
            periods[f] = [group['crosses'],last['scale'] if last else None,
                          last['bar_end'] if last else None]
        segments.append([item['window'],item['product'],item['contract'],digest,periods])
    cells = {}
    for cell in report['cells']:
        values = {}
        for key,v in dict(cell['windows'],all=cell['total']).items():
            counts = [v['counts'][k] for k in p.LABELS]
            half = [v['half_counts'][k] for k in p.LABELS]
            s.check(sum(counts)==sum(half)==v['crosses'] and
                    sum(v['unproven_reasons'].values())==counts[2], 'TOTAL')
            values[key] = [counts,half,v['unproven_reasons'].get('QUARTILE56_FEWER_THAN_20_PRIOR_CROSSES',0)]
        cells[cell['product']+'-'+cell['frequency']] = values
    s.check(len(cells)==60 and len(segments)==82 and
            sum(sum(v['all'][0]) for v in cells.values())==report['crosses'],'COVERAGE')
    return [report['products'],report['frequencies'],cells,segments]


def profiles():
    report = p.read_index()
    s.check(sha256(p.universe._bytes(report)).hexdigest()==PROFILES,'PROFILE_HASH')
    data = json.dumps(pack(report,p.read_segment),separators=(',',':')).replace('<',r'\u003c')
    return TEMPLATE.replace('@DATA@',data).replace('@FILE@',PROFILES)


def save(folder, html):
    raw = html.encode()
    path = folder/(sha256(raw).hexdigest()+'.html')
    if not path.exists():
        path.write_bytes(raw)
    s.check(path.read_bytes()==raw,'CONTENT')
    return path


TEMPLATE = """<!doctype html><html lang="zh-CN"><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>苏冰研究 · 零轴观察簿</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#112f36;background:#f3f6f5;font:15px/1.55 system-ui;font-variant-numeric:tabular-nums}
main{max-width:1200px;margin:auto;padding:3vw}header,.flex{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px}
h1{font-size:clamp(26px,3.5vw,40px);margin:3px 0}h2{font-size:21px;margin:0}p,small,footer{color:#4a6367}
select{font:inherit;background:#123c43;color:white;padding:11px;border-radius:9px;border:0}
.grid{display:grid;grid-template-columns:1.23fr 1fr;gap:16px;align-items:start}section,aside{background:white;padding:20px;border-radius:16px}
aside{position:sticky;top:14px}.matrix{display:grid;grid-template-columns:.62fr repeat(4,1fr);gap:4px;align-items:center;text-align:center}
button{font:inherit;text-align:right;border:1px solid transparent;cursor:pointer;border-radius:7px;background:#f5f8f9;padding:6px;color:inherit}
button:hover,button[aria-pressed=true]{border-color:#0d7769;background:#e4f4ef}
.track{height:6px;background:#d5dfe2;display:flex;overflow:hidden;border-radius:3px;margin-top:4px}
.track i:first-child,.n{background:#008571}.track i+i,.f{background:#8e68b6}.u{background:#d5dfe2}
em{display:inline-block;height:10px;width:10px;border-radius:3px;margin:0 4px 0 8px}
#stats{margin:14px 0 20px;color:#486168}#stats b{font-size:21px;color:#123c43}
#links{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:14px}
td,th{text-align:right;padding:8px 4px;border-bottom:1px solid #e6eeee}td:first-child,th:first-child{text-align:left}
a{color:#00685d}footer{margin:18px 0}#compare{background:#f4f8f8;border-radius:10px;padding:12px;margin:18px 0}
@media(max-width:870px){.grid{display:flex;flex-direction:column}section,aside{width:100%;padding:12px}aside{position:static}
.matrix{font-size:13px;gap:2px}button{padding:5px 3px}}
</style><main>
<header><div><small>苏冰研究　/　第 58 批　·　历史校准</small><h1>零轴观察簿</h1></div>
<select aria-label="观察窗口" id="window"><option value="all">两个窗口合计</option><option value="2023">2023 全年</option>
<option value="2024q1">2024 一季度</option></select></header>
<div class="flex" id="stats"></div><div class="grid"><section>
<div class="flex"><b>每格为交点总数</b><small><em class="n"></em>近零<em class="f"></em>偏远<em class="u"></em>未定</small></div>
<p>选中任一格查看实月。颜色表示各分类占本格的比例。</p><div class="matrix" id="matrix"></div></section>
<aside id="detail" aria-live="polite"><div class="flex"><h2 id="title"></h2><a href="#matrix">返回矩阵 ↑</a></div>
<div id="compare"></div><b>各实月的末次有效尺度</b><p id="scale"></p><div id="links"></div>
<p>点击合约查看逐交点原件。日期为北京时间，缺少正尺度时显示空缺。两窗重合实月分段列出，比较时每个实月仅取最后一次有效尺度。</p>
<details open><summary>如何读这张表</summary><p>同一实月、同一周期，取此前连续质量段内最近 20 个交点的绝对值，从小到大取第 15 个作尺度 Q75。当前距离不超过其一半归近，达到一倍归远。中间档和参照不足时未定。</p>
<p>上表对照的是第 47 批同约半倍法。分类覆盖率只说明能给出近远判断的比例。这里没有人工正确率、开仓建议或跨品种收益。</p></details></aside></div>
<footer>2023 全年及 2024 年第一季度　·　<a href="@FILE@.json">下载完整汇总</a></footer></main>
<script>
const [products,freqs,cells,segments]=@DATA@;
const $=id=>document.getElementById(id), fmt=n=>n.toLocaleString('zh-CN'),sum=a=>a.reduce((x,y)=>x+y,0);
const label=f=>f==='1d'?'日线':f, note=n=>Number(n).toFixed(3), span=$('window');
let selected='jm-15m';
function render(){
 const w=span.value, totals=[0,0,0];let grid='<small>品种</small>'+freqs.map(f=>'<b>'+label(f)+'</b>').join('');
 for(const p of products){
  grid+='<b>'+p.toUpperCase()+'</b>';
  for(const f of freqs){
   const k=p+'-'+f, a=cells[k][w][0],n=sum(a);
   a.forEach((x,i)=>totals[i]+=x);
   grid+=`<button data-key="${k}" aria-pressed="${selected===k}" aria-label="${k} 近远未定 ${a.join(' ')}">${fmt(n)}
    <div class="track">${a.slice(0,2).map(x=>'<i style="width:'+100*x/(n||1)+'%"></i>').join('')}</div></button>`;
  }
 }
 $('matrix').innerHTML=grid;
 const n=sum(totals);
 $('stats').innerHTML=['全部交点','近零','偏远','未定','可分类'].map((x,i)=>x+' <b>'+[n,...totals].map(fmt).concat(((n-totals[2])*100/n).toFixed(1)+'%')[i]+'</b>').map(x=>'<div>'+x+'</div>').join('');
 detail();
}
function detail(){
 const w=span.value,[p,f]=selected.split('-'),[a,b,short]=cells[selected][w];
 $('title').textContent=p.toUpperCase()+' · '+label(f);
 $('compare').innerHTML='<table><tr><th>方法</th><th>近零</th><th>偏远</th><th>未定</th></tr>'+
 [a,b].map((v,i)=>'<tr><td>'+['Q75','原半倍'][i]+'</td>'+v.map(x=>'<td>'+x+'</td>').join('')+'</tr>').join('')+
 '</table><small>Q75 未定中，参照不足 '+short+' 个，中间档 '+(a[2]-short)+' 个。</small>';
 const latest=new Map(), rows=[];
 for(const [windowKey,product,contract,digest,data] of segments){
  if(p!==product||(w!=='all'&&w!==windowKey))continue;
  const [n,q,t]=data[f];
  if(t&&(!latest.has(contract)||latest.get(contract)[0]<t))latest.set(contract,[t,Number(q)]);
  const date=t?new Date(Date.parse(t)+28800000).toISOString().slice(0,10):'—';
  rows.push(`<tr><td><a href="segments/${digest}.json">${contract}</a> · ${windowKey}</td><td>${n}</td><td>${date}</td><td>${q?note(q):'—'}</td></tr>`);
 }
 const qs=[...latest.values()].map(v=>v[1]);
 $('scale').textContent=qs.length+' 个实月有尺度。'+(qs.length>1?'最大值是最小值的 '+(Math.max(...qs)/Math.min(...qs)).toFixed(2)+' 倍。':'跨月比较证据不足。');
 $('links').innerHTML='<table><thead><tr><th>合约 · 窗口</th><th>交点</th><th>末次日期</th><th>Q75</th></tr></thead><tbody>'+rows.join('')+'</tbody></table>';
}
$('matrix').onclick=e=>{
 const hit=e.target.closest('button');if(!hit)return;
 selected=hit.dataset.key;document.querySelector('[aria-pressed=true]').setAttribute('aria-pressed','false');
 hit.setAttribute('aria-pressed','true');detail();
 if(innerWidth<=870)$('detail').scrollIntoView();
};
span.onchange=render;render();
</script></html>"""


if __name__=='__main__':
    print(save(p.OUTPUT,profiles()))
    print(save(s.OUTPUT,accounts()))
