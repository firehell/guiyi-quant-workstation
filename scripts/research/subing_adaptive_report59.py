"""Offline paired decision explanations and continuous equity charts."""
from datetime import datetime
from decimal import Decimal as D
from html import escape
from zoneinfo import ZoneInfo

from scripts.research import subing_adaptive_account59 as acct
from scripts.research import subing_adaptive_decisions59 as dec
from scripts.research import subing_adaptive_report58 as pages
from scripts.research import subing_original_owner28 as owner

BOOKS = 'dbbcaa7bbb33b0d85d2925fd1753c32b088ade038eab8ab1cd672629dacbc11a'
DECISIONS = 'e24a3a5996884a2007aa5dc3c76039888a79febcbff604330c67e9399986ac6c'
REPORT = acct.d.report
ACTION = {'WAIT_EVIDENCE':'待证','WAIT_OPENING_RANGE':'观察','OBSERVE':'观察','DO_NOT_OPEN':'放弃',
          'OPEN_LONG':'开多','OPEN_SHORT':'开空',None:'—'}
POSITION = {'FAR':'远','NEAR':'近','UNPROVEN':'未定'}
LOCAL = ZoneInfo('Asia/Shanghai')


def accounts():
    data = acct.d.read(acct.OUTPUT,BOOKS)
    baseline = acct.protocol()
    acct.check(data['protocol']==acct.PLAN and data['model']==acct.rank.PLAN and
               sorted(x['cost'] for x in data['results'])==sorted(baseline),'BOOKS')
    series = []
    for x in data['results']:
        parent = baseline[x['cost']]
        acct.check(parent['account']==x['parent'],'PAIR')
        series.append((dict(parent,label='前 20 点'),acct.c.OUTPUT,'../../subing-adaptive-56/continuous/accounts/'))
        series.append((dict(x,arm='Q',label='同约全前缀中位数',mode='median'),acct.OUTPUT,'accounts/'))
    labels = dict(BATCH='第 59 批',TITLE='近零尺度与账户结果',CHART='两种近零判断的累计结算净额',
                  TIP='同实月的两种尺度均只用严格在先交点，沿用同一套持仓管理与成本。',
                  NOTE='原档有末仓浮盈，压力两档净额均负。',FOLDER='')
    return REPORT.render(series,BOOKS,labels).replace('同约上四分位 · 同约全前缀中位数','同约全前缀中位数')


def when(t):
    return datetime.fromisoformat(t).astimezone(LOCAL).strftime('%Y-%m-%d %H:%M')


def note(x):
    facts = x['facts']
    gate = facts['gate']
    if gate.startswith('A27_'):
        return '相邻上级前收高于均线'
    if gate.startswith('A16_'):
        return '30、60 分钟斜率相反'
    if gate.startswith('LOCAL_'):
        return '本级均线方向相反'
    dec.check(gate==dec.GEOMETRY,'GATE')
    if x['rank59']['action']=='WAIT_OPENING_RANGE':
        return '开盘区间待证，未计明确命中'
    return '中位数法判远' if x['rank59']['geometry']=='FAR' else '技术条件通过'


def explain(x):
    facts = x['facts']
    p,k,f,day,t,side = x['key']
    signed = '金叉' if side=='LONG' else '死叉'
    name = escape('/'.join(x['cases']))
    proof = [f"{freq} · {when(v['bar_end'])}　收盘 {D(v['close']):f}　EMA21 {D(v['ema']):.4f}　斜率 {D(v['slope']):+.4f}"
             for freq,v in facts['upper'].items()]
    correction = '本题原判开空，批注 A25 已更正为不开空。' if name=='U01' else ''
    reason = note(x)
    lanes = '　'.join(label+' '+ACTION[x[method]['action']] for label,method in
                      [('前 20 点上四分位','q75'),('全前缀中位数','rank59'),('事后代入人工近远','answered_only')])
    return (f'<summary>{name}　{k} · {f}　{when(t)}　{signed}　{reason}</summary>'
            f'<p>实量 {int(D(facts["volume"])):,} 手，前根 {int(D(facts["previous_volume"])):,} 手。'
            f'本级 EMA21 斜率 {D(facts["local_slope"]):+.4f}。{correction}</p>'
            f'<p>{"<br>".join(proof)}</p><p>{lanes}</p>')


def decisions():
    data = acct.d.read(dec.OUTPUT,DECISIONS)
    models = acct.d.read(dec.OUTPUT/'technical',data['technical'])
    dec.check(data['protocol']==models['protocol']==dec.PLAN and data['source']==dec.SOURCE,'SOURCE')
    rows = data['rows']
    dec.check(len(rows)==35 and all({k:x[k] for k in m}==m for x,m in zip(rows,models['rows'],strict=True)),
              'TECHNICAL')
    corrections = owner.report()['answers']
    dec.check('不应该开空' in corrections['A25'],'REVIEW12')
    content = []
    for x in rows:
        model = x['rank59']
        actual = x['actual']
        split = x['equal'] and actual!=x['equal']
        different = model['category']!=dec.a.action_class(actual)
        reason = '不一致' if different else '一致'
        cols = [x['key'][1]+' · '+x['key'][2],POSITION[x['human_geometry']]+' / '+POSITION[model['geometry']],
                ACTION[actual],ACTION[x['equal']],ACTION[model['action']],reason]
        content.append(f'<tr data-diff="{int(different)}" data-volume="{int(bool(split))}"><td>'
                       f'<details>{explain(x)}</details></td>'+''.join('<td>'+escape(v)+'</td>' for v in cols)+'</tr>')
    return PAGE.replace('@TABLE@',''.join(content)).replace('@ID@',DECISIONS).replace('@TECH@',data['technical'])


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>苏冰 · 开仓判断对照</title>
<style>
*{box-sizing:border-box}body{background:#f2f5f4;color:#153331;font:15px/1.65 system-ui;margin:0}
main{max-width:1350px;margin:auto;padding:3vw}small,a{color:#006b63}h1{font-size:clamp(23px,3vw,36px);margin:6px 0}
p,footer{color:#4d6460}header{display:flex;flex-wrap:wrap;gap:12px;align-items:center}
button{font:inherit;cursor:pointer;border:0;background:#dce9e5;padding:8px 14px;color:inherit;border-radius:9px}
button[aria-pressed=true]{color:white;background:#115149}section{background:white;padding:12px 14px;border-radius:14px;margin:15px 0;overflow:auto}
table{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:11px 7px;vertical-align:top;border-bottom:1px solid #e1ebe7;white-space:nowrap}
summary{cursor:pointer;white-space:normal}details p{white-space:normal;max-width:550px}td:first-child{min-width:285px}
th{font-weight:500;color:#45655d}td:last-child{font-weight:600;color:#006b63}tr[data-diff="1"] td:last-child{color:#af4424}
@media(max-width:720px){thead{display:none}tr:not([hidden]){display:grid;grid-template-columns:repeat(3,1fr);padding:8px 0;border-bottom:2px solid #e1ebe7}
td:first-child{grid-column:1/-1;min-width:0}td{padding:6px 2px;white-space:normal}td:before{content:attr(data-label);display:block;color:#57746d;font-size:12px}}
</style><main><small>第 59 批　/　已答历史图　/　北京时间</small><h1>近零判对以后，为什么仍会做出不同决定？</h1>
<p>点击题号查看当时已完成的上级价格、均线方向和不同方法的决定。表中模型采用全前缀中位数。近远一列按人工、模型排列。实量和等量均为历史原答，横线代表没有等量答复。最后一列比较实量动作。A12c 虽同为观察，开盘区间缺证，未计明确命中。</p>
<header><button data-key="all" aria-pressed="true">全部</button><button data-key="diff" aria-pressed="false">实量分歧</button>
<button data-key="volume" aria-pressed="false">实量和等量原答不同</button><b id="count"></b></header>
<section><table><thead><tr><th>图例 · 点击展开</th><th>合约与周期</th><th>近远</th><th>实量</th><th>等量</th><th>模型</th><th>对照</th></tr></thead>
<tbody>@TABLE@</tbody></table></section>
<footer>U01 的原答“开空”后来更正为不开空。A9 的上级冲突保留旧答。按 A23，单独缩量不否决同向近零入场。假设等量与事后人工近远只供解释。
<a href="@ID@.json">对照原件</a>　<a href="technical/@TECH@.json">技术判断</a></footer></main>
<script>
const rows=[...document.querySelectorAll('tbody tr')], buttons=[...document.querySelectorAll('button')];
const labels=[...document.querySelectorAll('th')].map(t=>t.textContent);
for(const row of rows)[...row.cells].forEach((c,i)=>c.dataset.label=i?labels[i]:'');
function show(key){
 for(const b of buttons)b.setAttribute('aria-pressed',b.dataset.key===key);
 for(const r of rows)r.hidden=key!=='all'&&r.dataset[key]!=='1';
 document.querySelector('#count').textContent=rows.filter(r=>!r.hidden).length+' 张';
}
buttons.forEach(b=>b.onclick=()=>show(b.dataset.key));show('all');
</script></html>"""


if __name__=='__main__':
    print(pages.save(acct.OUTPUT,accounts()))
    print(pages.save(dec.OUTPUT,decisions()))
