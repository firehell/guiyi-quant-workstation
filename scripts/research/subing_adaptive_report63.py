"""Read-only case explorer for existing development answers and hypothetical classifications."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from hashlib import sha256
import json

from scripts.research import subing_adaptive_ceiling63 as cap

CEILING = 'e2521d85af86b35c1514287509e30fbc3be717cc9e41342399598955a5e2392a'
WIDTH = 'd16e6defd3d3799fcf4a418b0a33279708d7b814206f54fde28819038dd3eeca'
WHY = {'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE':'相邻上级价格',
       'A16_OPPOSITE_30M_AND_60M_AVERAGES':'上级斜率冲突',
       'LOCAL_AVERAGE_NOT_WITH_TRADE':'本级斜率',
       'DIFFERENT_ACTIONS_AT_SAME_POINT':'两档量不同判','OBSERVE_UNAVAILABLE':'缺观察分支'}
ACT = {'OBSERVE':'观察','OPEN_LONG':'开多','OPEN_SHORT':'开空','DO_NOT_OPEN':'放弃',
       'WAIT_OPENING_RANGE':'等开盘区间',None:'未答'}


def data():
    records = cap.w.read(cap.OUTPUT,CEILING)
    labels = cap.w.read(cap.p.OUTPUT,cap.ANSWERS)
    accounts = cap.w.read(cap.w.OUTPUT,WIDTH)
    cap.check(records['answers']==cap.ANSWERS and records['protocol']==cap.PLAN and
              accounts['market']==labels['market']==cap.w.MARKET,'SOURCES')
    facts = {tuple(x['key']):x for x in labels['actions']['rows']}
    data = {}
    for name,group in records['results'].items():
        issues = {tuple(x['names']):(WHY[k],x['misses']) for k,g in group['all']['minimum_misses'].items() for x in g}
        rows = []
        for r in group['rows']:
            if not r['answers']:
                continue
            item = facts[tuple(r['key'])]
            f = item['facts']
            _,contract,freq,_,at,side = r['key']
            time = datetime.fromisoformat(at).astimezone(timezone(timedelta(hours=8)))
            cause,loss = issues.get(tuple(r['names']),('可匹配',0))
            upper = [f"{k} 收盘相对均线 {D(x['close'])-D(x['ema']):+.4f}，斜率 {D(x['slope']):+.4f}"
                     for k,x in f['upper'].items()]
            rows.append(dict(title=' / '.join(r['names']),cause=cause,loss=loss,
                market=f"{contract} · {freq} · {'金叉' if side=='LONG' else '死叉'}",
                time=time.strftime('%Y-%m-%d %H:%M'),actual=ACT[r['answers']['actual']],equal=ACT[r['answers']['equal']],
                near=ACT[r['options']['NEAR']['action']],far=ACT[r['options']['FAR']['action']],
                model=ACT[item['percentile63']['action']],geometry='近' if r['human']=='NEAR' else '远',
                volume=f"{D(f['volume']):,.0f} / {D(f['previous_volume']):,.0f}",
                slopes='　'.join([f"本级斜率 {D(f['local_slope']):+.4f}",*upper])))
        cap.check(len(rows)==35 and sum(r['loss'] for r in rows)==67-group['all']['free']['both_lanes'],'MISSES')
        data[name] = dict(rows=rows,cap=group['all']['free']['both_lanes'])
    return json.dumps(data,ensure_ascii=False).replace('<',r'\u003c')


def save():
    html = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>苏冰 · 同一交点的两种判断</title><style>
*{box-sizing:border-box}body{font:16px/1.6 system-ui;background:#f3f5f3;color:#173846;max-width:1200px;padding:3vw;margin:auto}
h1{font-size:clamp(24px,3vw,38px);line-height:1.2}h2{font-size:19px;margin:0}p{margin:8px 0;color:#49616a}
b,a{color:#00665c}section,article{padding:18px;background:white;border:1px solid #dbe5e2;border-radius:14px}
section{margin:20px 0}select{font:inherit;background:#fff;color:inherit;border:1px solid #a5bbbd;padding:8px;border-radius:6px;margin:4px}
main{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(min(430px,100%),1fr))}
small{color:#516971}header{font-size:14px;letter-spacing:.06em}table{font-variant-numeric:tabular-nums;width:100%;font-size:14px;text-align:left;border-collapse:collapse;margin:12px 0}
td,th{padding:6px;border-bottom:1px solid #dce4e4}tr:first-child{background:#eaf3f1}
strong{color:#a84f14}footer{margin:22px 0}progress{width:100%;height:14px;accent-color:#07766d}
</style>
<header>苏冰　/　63　·　历史开发图　·　北京时间</header>
<h1>只改近零，哪些动作仍对不上？</h1>
<p>35 张实量图中有 32 张也回答了等量。每图保持其他条件不变，两档共用同一个近远判断。下方两列推演展示机器可作出的动作，等量只供比较。</p>
<section><label>人工记录<select id="era"><option value="revised">含 U01 实量更正</option><option value="original">保留早期原答</option></select></label>
<h2 id="max"></h2><progress id="bar" max="67"></progress>
<p>这是事后为每图选最有利判法得到的理论上限，不能用于预测。等开盘区间按观察计，证据不足的等待另行核对。</p>
<label>查看<select id="reason"></select></label> <b id="summary" aria-live="polite"></b>
</section><main id="list"></main>
<footer>核对原件　<a href="@cap.json">逐图上界</a>　<a href="../percentile/@labels.json">实际评分</a>　<a href="../width/@width.json">候选账户</a></footer>
<script>
const data=@data,el=id=>document.getElementById(id),scope=el('reason');
scope.add(new Option('仍有分歧','miss'));scope.add(new Option('全部图','all'));
for(const item of new Set(Object.values(data).flatMap(d=>d.rows.map(x=>x.cause))))scope.add(new Option(item,item));
function draw(){
 const {rows,cap}=data[el('era').value],why=scope.value;
 const shown=rows.filter(r=>why==='all'||(why==='miss'&&r.loss)||r.cause===why);
 el('max').textContent='整批最多匹配 '+cap+' / 67 个动作';el('bar').value=cap;
 el('summary').textContent=shown.length+' 张图，至少 '+shown.reduce((acc,r)=>acc+r.loss,0)+' 个动作有分歧';
 const list=el('list');list.replaceChildren();
 function add(parent,tag,value){const child=document.createElement(tag);child.textContent=value;parent.append(child);return child}
 for(const r of shown){
  let box=add(list,'article','');add(box,'h2',r.title+'　'+r.market);add(box,'small',r.time+'　人工判'+r.geometry);
  add(box,r.loss?'strong':'b','　'+r.cause);
  const table=add(box,'table','');
  for(const line of [['情景','人工','机器判近时','机器判远时'],['实量',r.actual,r.near,r.far],['等量',r.equal,r.near,r.far]]){
   const tr=table.insertRow();for(const cell of line)tr.insertCell().textContent=cell}
  add(box,'p','75% 分位模型实际输出为'+r.model+'。本根 / 前根量为 '+r.volume+' 手。');
  add(box,'small',r.slopes)
 }
}
el('era').onchange=scope.onchange=draw;draw();
</script></html>"""
    raw = html.replace('@cap',CEILING).replace('@labels',cap.ANSWERS).replace('@width',WIDTH).replace('@data',data()).encode()
    target = cap.OUTPUT/(sha256(raw).hexdigest()+'.html')
    if not target.exists():
        target.write_bytes(raw)
    cap.check(target.read_bytes()==raw,'HTML')
    return target


if __name__=='__main__':
    print(save())
