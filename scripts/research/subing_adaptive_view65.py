"""Offline comparison of the five distinct entry sets, with economic outcomes hidden by default."""
from datetime import timezone, timedelta
from hashlib import sha256
from decimal import Decimal as D
import json

from scripts.research import subing_adaptive_inside65 as s

SUMMARY = 'a9843a265ada114a7b2c56fbad5800e158f06406a64905520ab76d0f8f21ae09'
STATUS = {'SLIPPAGE_OUTSIDE_BAR':'报价越界', 'SAME_CLOCK_CHANGE_OR_OCCUPIED':'同刻变动或占仓',
          'P7_PRODUCT_NET_LOSS_STREAK':'连亏暂停', 'FILLED':'模拟成交', 'CANCELLED:NO_LONGER_RANK1':'换月取消'}


def data():
    summary = s.READ(s.OUTPUT,SUMMARY)
    seal = s.READ(s.OUTPUT,summary['seal'])
    s.require(summary['protocol']==seal['protocol']==s.PLAN and summary['source']==s.pair.PARENT,'INPUT')
    options = summary['evidence']['options']
    cases = [x for x in seal['observations'] if x['at'] in options and len(options[x['at']])>1]
    s.require(len(cases)==4 and len(seal['groups'])==5,'SCOPE')
    pairs = []
    for x in cases:
        when = s.AT(x['at']).astimezone(timezone(timedelta(hours=8)))
        previous = s.AT(x['points'][0]['at']).astimezone(when.tzinfo)
        pairs.append(dict(clock=when.strftime('%Y-%m-%d %H:%M'),contract=x['contract'],
                          previous=previous.strftime('%m-%d %H:%M'),
                          prices=[f"{D(p['price']):,.1f}" for p in x['points']],
                          averages=[f"{D(p['vwap']):,.4f}" for p in x['points']]))
    groups = []
    for group in seal['groups']:
        selected = [x['at'] in group['added'] for x in cases]
        lanes = []
        for index in ('1','2'):
            result = summary['results'][index]
            row = result['cases'][group['id']]
            changes = row['changes']
            new = {p['key'][2]:p for p in changes['paths'] if p['before']=='NO_SIGNAL'}
            s.require(sorted(new)==group['added'] and D(changes['delta'])==
                      D(row['metrics']['net'])-D(result['baseline']['net']),'BRIDGE')
            outcomes = []
            for x in cases:
                z = new.get(x['at'])
                outcomes.append('等待' if not z else STATUS[z['after']]+
                                (f" {D(z['delta']):+,.2f}" if z['after']=='FILLED' else ''))
            lanes.append(dict(net=f"{D(row['metrics']['net']):+,.2f}",delta=f"{D(changes['delta']):+,.2f}",
                              dd=f"{D(row['metrics']['relative_dd']):.2%}",results=outcomes,
                              account=row['account'],fills=changes['results'].get('FILLED',0)))
        groups.append(dict(selected=selected,rules=len(group['masks']),count=len(group['added']),lanes=lanes))
    return dict(pairs=pairs,groups=groups,seal=summary['seal'],summary=SUMMARY)


def save():
    payload = json.dumps(data(),ensure_ascii=False).replace('<','\\u003c')
    html = """<!doctype html><html lang=zh-CN><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>焦煤 15 分钟 · 开盘区间复查</title>
<style>
body{background:#f2f5f5;color:#18383e;font:16px/1.65 system-ui;margin:0}main{max-width:950px;margin:auto;padding:4vw}
small,a{color:#246e70}h1,h2{line-height:1.32}h1{font-size:clamp(25px,4vw,40px)}h2{font-size:20px}
section,article{background:white;border:1px solid #d2dfdf;padding:16px 20px;border-radius:14px}
section{margin:18px 0}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(310px,100%),1fr));gap:12px}
select{font:inherit;border:1px solid #9db2b2;background:white;color:inherit;border-radius:8px;padding:6px}
article p{font-variant-numeric:tabular-nums;margin:4px 0}b{color:#086c65}strong{color:#8c4e0a}
#perf{background:#16363c;color:white}#perf a{color:#aceadd}label{display:inline-block;margin:5px 12px 5px 0}a{padding-right:12px}
</style><main><small>苏冰 · 第 65 批　/　开发历史　/　北京时间</small>
<h1>开盘区间里，哪四次金叉会有分歧？</h1>
<p>2023 年 1 月至 2026 年 3 月，焦煤 10 个实月共 1,379 个交点。固定中位数候选后，17 个多头机会符合区间内收盘抬高等条件。其中 13 个在所有解释下都进入技术申请，另 4 个取决于怎么看成交均价。</p>
<section><label>区间内条件　<select id=arm>
<option>两次都在均价上且均价升</option><option>本次在均价上且均价升</option><option>仅要求均价升</option>
<option>仅要求本次在均价上</option><option>不再要求均价条件</option></select></label>
<p id=summary></p>以上为实际信号集合的代表解释。共同要求收盘抬高和有效均价。两张 P18 原图与全部 19 种单调解释相容。仅核对区间例外，未据此确认原版。</section>
<h2>同一交易日的两根相邻完成线</h2><p>前根和本根各为 15 分钟。夜盘与次日日盘按交易日衔接，JM2501 的两根线横跨周末。</p><div class=cards id=cards></div>
<section><label><input type=checkbox id=show> 展开模拟成交与收益</label><label>不利滑点　<select id=ticks><option>一跳</option><option>两跳</option></select></label></section>
<section id=perf hidden></section>
<p>常规执行，初始 100 万元，已扣费用，净额含末仓结算浮盈。每组单独从首日重放。回撤按分钟权益计算。只用于研究，未动用样本外行情。</p>
<footer></footer></main>
<script>
const d=@data, el=id=>document.getElementById(id);
function draw(){
const g=d.groups[el('arm').selectedIndex],v=g.lanes[el('ticks').selectedIndex],show=el('show').checked;
el('summary').textContent=g.rules+' 种解释得到同一组申请，共新增 '+g.count+' 个技术机会。';
el('cards').innerHTML=d.pairs.map((p,j)=>`<article><small>${p.contract}　${p.clock}</small>
<p>前根　${p.previous}</p><p>收盘　${p.prices.join(' → ')}</p><p>均价　${p.averages.join(' → ')}</p>
${g.selected[j]?'<b>提出申请</b>':'<strong>继续等待</strong>'}
${show&&g.selected[j]?' · '+v.results[j]:''}</article>`).join('');
el('perf').hidden=!show;
el('perf').innerHTML=show?`新增申请中 ${v.fills} 笔成交。全账户净额 ${v.net} 元，较只认 P17 越界的同档基准变化 ${v.delta} 元，最大回撤 ${v.dd}。
<p>逐卡金额为该笔贡献。账户变化还包含后续机会、占仓及连亏暂停。</p><a href="accounts/${v.account}.json">本组账本</a>`:'';
}
for (const k of ['arm','ticks','show'])el(k).onchange=draw;
document.querySelector('footer').innerHTML=`<a href="${d.seal}.json">判据与输入</a><a href="${d.summary}.json">逐笔复算</a>`;draw();
</script></html>"""
    raw = html.replace('@data',payload).encode()
    path = s.OUTPUT/(sha256(raw).hexdigest()+'.html')
    if not path.exists():
        path.write_bytes(raw)
    s.require(path.read_bytes()==raw,'HTML')
    return path


if __name__=='__main__':
    print(save())
