"""Offline drill-down. Only fixed evidence is rendered, with no future predictions."""
from datetime import timedelta, timezone
from hashlib import sha256
import json

from scripts.research import subing_original_separation62 as s

TRANSFER = 'af27ae07c4d102049db4f179d0f113a72b7903e6de4e5b62d1d7a72194a819f5'
JOINT = 'ef10eb6a0de005b9a901eab8648fad2053ada45e5f9c59cef799e2e8dd9ee19a'
TAGS = {'D3':'待判近零','D3_AND_OPENING':'待判近零及开盘','LOCAL_AVERAGE_NOT_WITH_TRADE':'本级斜率否决',
        'A16_OPPOSITE_30M_AND_60M_AVERAGES':'上级斜率否决','A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE':'上级价格否决'}
RESULTS = {'FILLED':'成交','SAME_CLOCK_CHANGE_OR_OCCUPIED':'占仓或同刻变动','P7_PRODUCT_NET_LOSS_STREAK':'连亏暂停',
           'SLIPPAGE_OUTSIDE_BAR':'报价越界','CANCELLED:NO_LONGER_RANK1':'换月取消'}
EVIDENCE = {'NO_DONOR':'缺同组参照','UNDECIDED':'仍未定','NEAR':'推近','FAR':'推远'}


def data():
    read, d = s.h.d.read,s.D
    ledger = read(s.OUTPUT,s.SUMMARY)
    rows = read(s.OUTPUT,s.SEALED)['rows']
    study = read(s.OUTPUT,TRANSFER)
    joint = read(s.grid.ROOT/'output/subing-adaptive-62/joint',JOINT)
    s.require(study['parent']==s.SUMMARY and ledger['seal']==s.SEALED and ledger['original_net'] is None,'LINK')
    learned = {x['at']:EVIDENCE[x['verdict']] for x in study['tables']['earlier']['events']}
    matrix, outcomes = [], []
    for ticks in ('1','2'):
        account = ledger['accounts'][ticks]
        arms = joint['results'][ticks]['accounts']
        s.require(arms['original']['account']==account['account'],'ACCOUNT')
        matrix.append([[name,r['signals'],f"{d(r['realized']):+,.2f}",f"{d(r['floating']):+,.2f}",
                        f"{d(r['net']):+,.2f}",f"{d(r['relative_dd']):.2%}"] for name,r in (
                        ('中位数基准',arms['original']),('仅同场次',arms['session']),
                        ('仅箱内缩量等待',arms['box_volume']),('两项联用',arms['joint']))])
        outcomes.append({x['at']:RESULTS[x['status']]+(f" {d(x['settled']):+,.2f}" if x['settled'] is not None else '')
                         for x in account['requests']})
    s.require(len(learned)==518 and outcomes[0].keys()==outcomes[1].keys() and len(outcomes[0])==341,'ROWS')
    table = []
    for row in rows:
        at = row['at']
        local = s.e.AT(at).astimezone(timezone(timedelta(hours=8)))
        table.append([local.strftime('%Y-%m-%d %H:%M'),row['contract'],'金叉' if row['side']=='LONG' else '死叉',
                      f"{d(row['height']):+.4f}",TAGS[row['gap']],learned.get(at,'—'),
                      *[items.get(at,'—') for items in outcomes]])
    return json.dumps([matrix,table],ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')


def save():
    html = """<!DOCTYPE html><html lang="zh-CN"><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>焦煤 · 原版证据与候选账本</title>
<style>
*{box-sizing:border-box}body{margin:auto;background:#f6f6f1;color:#183844;font:15px/1.6 system-ui;padding:3vw;max-width:1280px}
h1,h2{line-height:1.25;letter-spacing:-.03em}h1{font-size:clamp(24px,4vw,38px);margin:10px 0}
section{background:white;border:1px solid #dce3df;padding:2vw;margin:20px 0;border-radius:14px}
small,a,b{color:#086a65}small{font-weight:bold;letter-spacing:.07em}p{color:#4b626a}
select{padding:8px 10px;border:1px solid #bdcec7;border-radius:6px;color:inherit;background:#fff;font:inherit;margin:3px}
.scroll{overflow:auto;max-height:65vh}table{width:100%;border-collapse:collapse;text-align:right;white-space:nowrap;font-size:14px;font-variant-numeric:tabular-nums}
td,th{padding:8px 10px;border-bottom:1px solid #e6eae8}th{background:#e4eeea;position:sticky;top:0}td:first-child,th:first-child{text-align:left}
tr:hover{background:#f2f7f5}#totals tr:last-child{font-weight:bold;background:#f4f3e7}
</style><small>苏冰研究　/　62　·　JM 15 分钟　·　2023.01.03 – 2026.03.31</small>
<h1>哪些交点能由原版独立判断？</h1>
<p>1,379 个交点中，原版明确否决 <b>726</b> 个，等待近零证据 <b>653</b> 个。中位数候选从等待组提出 341 次申请。原版自主收益未能确定。</p>
<section><h2>候选连续账户</h2>
<label>原费率下的不利滑点 <select id="cost"><option value="0">一跳</option><option value="1">两跳</option></select></label>
<p>起始 100 万元，金额单位为元。每档都保留期末持仓。最大回撤按分钟权益计算。</p>
<div class="scroll"><table><thead><tr><th>假设<th>技术申请<th>现金变动<th>末仓浮盈<th>结算净变动<th>最大回撤</thead><tbody id="totals"></tbody></table></div>
<p>两项联用在一跳下盈利 6 季，两跳下盈利 4 季。全段共 13 季，属于开发回放。</p></section>
<section><h2>逐点查看中位数基准</h2>
<p>两列滑点并排展示。成交金额为该轮净变动，含未平仓结算。横线表示未申请或未参与跨合约诊断。跨合约推断使用事后批注，未参与交易。</p>
<div id="filters"></div><p id="count" aria-live="polite"></p>
<div class="scroll"><table><thead><tr><th>北京时间<th>实月<th>交叉<th>交点<th>原版证据<th>较早合约推断<th>一跳结果<th>两跳结果</thead><tbody id="events"></tbody></table></div></section>
<p>查看原件　<a href="@seal.json">原版判断</a>　<a href="@sum.json">基准归因</a>　<a href="@transfer.json">合约排除</a>　<a href="../../subing-adaptive-62/joint/@joint.json">联合对照</a></p>
<script>
const [matrix,rows]=@data,el=id=>document.getElementById(id);
function show(id,arr){const body=el(id);body.replaceChildren();for(const r of arr){let tr=body.insertRow();for(const value of r)tr.insertCell().textContent=value}}
const choices=[];
for(const [i,title] of [[1,'全部实月'],[2,'全部交叉'],[4,'全部原版判断'],[5,'全部推断'],[6,'全部申请状态']]){
 let sel=document.createElement('select');sel.id='col'+i;sel.setAttribute('aria-label',title);sel.add(new Option(title,''));
 const key=r=>i===6?(r[i]==='—'?'未申请':'已申请'):r[i];
 for(const v of [...new Set(rows.map(key))].sort())sel.add(new Option(v,v));
 choices.push(r=>!sel.value||sel.value===key(r));sel.onchange=refresh;el('filters').append(sel)
}
function refresh(){const picked=rows.filter(r=>choices.every(f=>f(r)));show('events',picked);
 el('count').textContent='选中 '+picked.length+' 个交点　·　一跳成交 '+picked.filter(r=>r[6].startsWith('成交')).length+' 笔　·　两跳成交 '+picked.filter(r=>r[7].startsWith('成交')).length+' 笔'}
el('cost').onchange=()=>show('totals',matrix[el('cost').value]);el('cost').onchange();refresh()
</script></html>"""
    raw = (html.replace('@seal',s.SEALED).replace('@sum',s.SUMMARY).replace('@joint',JOINT)
           .replace('@transfer',TRANSFER).replace('@data',data())).encode()
    path = s.OUTPUT/(sha256(raw).hexdigest()+'.html')
    if not path.exists():
        path.write_bytes(raw)
    s.require(path.read_bytes()==raw,'HTML')
    return path


if __name__=='__main__':
    print(save())
