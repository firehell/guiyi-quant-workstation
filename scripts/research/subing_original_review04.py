"""Build the public first sealed question and a separate, optional clarification sheet."""

import base64
from datetime import datetime
from pathlib import Path

from scripts.research import subing_original_window_check as check

window = check.w
PUBLIC = window.OUTPUT / 'public'
IMAGE = '946e6b08c5c1d2400d3a427df4d60276c868354e69615855ea65a168224b909e'
EARLIER = '95df3e4f7b5294d12f61eb2607899b84a387970d738bbb1029364b6e6ed0aac9'


def image(path: Path, digest: str) -> str:
    raw = path.read_bytes()
    if window.seal.digest(raw) != digest:
        raise ValueError('ORIGINAL_PUBLIC_IMAGE_CHANGED')
    return 'data:image/png;base64,' + base64.b64encode(raw).decode('ascii')


def build():
    check.verify('blind', check.BLIND_FIRST)
    receipt = window.json.loads((PUBLIC / '01.json').read_bytes())
    if (receipt['seal_sha256'] != check.BLIND_FIRST or receipt['image_sha256'] != IMAGE
            or datetime.fromisoformat(receipt['sealed_at']) >= datetime.fromisoformat(receipt['rendered_at'])):
        raise ValueError('ORIGINAL_PUBLIC_IMAGE_SEQUENCE')
    page = HTML.replace('@LOCK@', check.BLIND_FIRST).replace('@NEW@', image(PUBLIC / '01.png', IMAGE))
    return page.replace('@OLD@', image(window.ROOT / 'output/subing-original-four-chart-review/count-d.png', EARLIER))


HTML = r"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:">
<title>苏冰 Original · 独立图 01 和批注 04</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f5f4;color:#172b34;font:16px/1.65 system-ui,sans-serif}
main{max-width:1140px;margin:auto;padding:24px 14px 120px}section,details{border:1px solid #d4deda;border-radius:16px;background:white;padding:clamp(14px,3vw,32px);margin:18px 0}
h1,h2,h3,p{margin:5px 0 12px}h1{font-size:clamp(23px,3.5vw,32px)}h2{font-size:21px}h3,summary{font-size:17px;font-weight:650}
small,p{color:#526771}img{display:block;width:100%;height:auto}b{color:#087269}summary,label,button{cursor:pointer}
article{padding:16px 0;border-top:1px solid #e1e7e4}label{display:inline-flex;align-items:center;gap:6px;padding:8px 12px;background:#f3f6f7;border-radius:9px;margin:3px}
label:has(:checked){background:#d5f0ea;color:#065e54}input{accent-color:#087269}
textarea{display:block;width:100%;font:inherit;border:1px solid #cad5d5;padding:9px;border-radius:8px;margin-top:8px;resize:vertical}
footer{position:fixed;bottom:0;left:0;right:0;background:#102c34;color:white;display:flex;justify-content:center;align-items:center;gap:16px;padding:12px}
button{font:inherit;border:none;background:#b9ecd9;color:#133235;font-weight:650;padding:9px 14px;border-radius:9px}
#status{font-size:14px}#preview{min-height:140px}code{overflow-wrap:anywhere;font-size:12px}
</style>
<main>
<b>归一量化　 /　苏冰 Original　 /　离线研究</b>
<h1>焦煤 15 分钟 · 独立图 01</h1>
<p>先看图给出自己的判断。只填这一题也可以。下方的规则批注单独记录，空白项保留未审。</p>
<section><h2>JM2605　2026 年 4 月 14 日 09:15</h2>
<p>假定当前空仓，只看图中已完成的行情。第三问仅替换本根成交量，不影响后续持仓跟踪。</p>
<img src="@NEW@" alt="截至该根的焦煤价格、EMA21、MACD、量能和三根已完成日线">
<div id="blind"></div>
<small>本地答前封存 SHA-256　<code>@LOCK@</code></small></section>
<details id="notes"><summary>批注 04　·　5 项规则分歧，按需展开</summary>
<p>以下是已看过的材料和规则讨论，单独归档。若选项没有准确表达你的做法，直接填备注即可。</p>
<img src="@OLD@" alt="旧图 D，2 月 3 日夜盘前低失守">
<div id="rules"></div></details>
<h2>本次回传内容</h2><p>仅保存在当前浏览器。复制后粘回对话，页面不会自动提交。无法复制时，可直接选中下框文字。</p>
<textarea id="preview" readonly aria-label="本次回传内容"></textarea></main>
<footer><span id="status" role="status"></span><button type="button" id="copy">复制已答内容</button></footer>
<script>
const questions=[
['N1','交点算零轴附近吗？','',['算近零','偏远','不确定']],
['N2','按实际成交量，你此刻会怎么做？','',['开多','先观察','放弃这次机会','不确定']],
['N3','若本根成交量与前根持平呢？','',['开多','先观察','放弃这次机会','不确定']],
['B13','2 月 3 日夜盘与 2 月 4 日下午，是同一段持仓吗？','旧图 D 的 21:45 收 1175，前低 1176.5。次日 09:15 收 1168.5，EMA21 约 1169.85。此前你确认 13:45 是第一次有效收破。假定 21:15 开多后持续按 15 分钟管理，前两处应怎样处理？',['夜盘先减，次日上午清仓，下午另算','仍以 13:45 为首次，前两处有例外','下午只是给定仓位的独立图例','资料不足']],
['S1','空头的第一次、第二次收破前高与均线如何处理？','假定管理周期不变、持空 4 手、未触及入场前日高。请说明首次收在前高之上、反弹后再次突破，以及单独收上管理周期 EMA21 时各平几手。',[]],
['S2','空头向下突破后收回已确认的箱体，或出现底背离时怎么做？','请区分收回箱内、收破箱顶、底背离出现和随后金叉。若空头也按六根交接，请说明怎么数。',[]],
['P6','初始止损和每笔能承受的金额怎么定？','例如一笔焦煤 15 分钟多单，你以哪个价位做初始保护，是否留缓冲？单笔预算按什么基数，是否计入手续费与滑点？暂未固定的部分可直接写未定。',[]],
['P7','日损、连续亏损和恢复开仓的口径是什么？','日损按实亏还是含浮亏、触线后是否全部清仓？连续亏几笔停手、按品种还是全账户？跨交易日后要满足哪些条件才恢复？',[]]];
const el=id=>document.getElementById(id), key='original-review04-@LOCK@', items=[];
let memory={};try{memory=JSON.parse(localStorage.getItem(key)||'{}')}catch{}
for(const [id,title,hint,options] of questions){
 const node=document.createElement('article'), h=document.createElement('h3');
 h.textContent=id+'　'+title;node.append(h);
 if(hint){const p=document.createElement('p');p.textContent=hint;node.append(p)}
 for(const opt of options){
 const label=document.createElement('label'), r=document.createElement('input');r.type='radio';r.name=id;r.value=opt;
 r.checked=memory[id]?.answer===opt;label.append(r,opt);node.append(label)}
 const note=document.createElement('textarea');note.rows=options.length?1:2;note.placeholder=options.length?'可补充理由':'填写判断或保持未审';
 note.setAttribute('aria-label',id+' 备注');note.value=memory[id]?.note||'';node.append(note);
 el(id.startsWith('N')?'blind':'rules').append(node);items.push({node,id,title,note})
}
function update(){
 let output=[],state={},pending=[];
 for(const {node,id,title,note} of items){
 const answer=node.querySelector('input:checked')?.value||'',text=note.value.trim();
 state[id]={answer,note:text};
 if(!answer&&!text){pending.push(id);continue}
 output.push('['+id+'] '+title+'　'+[answer,text].filter(Boolean).join('，'))}
 let msg='已填 '+output.length+' / '+items.length;
 try{localStorage.setItem(key,JSON.stringify(state))}catch{msg+=' · 仅本页'}
 el('status').textContent=msg;el('copy').disabled=!output.length;
 el('preview').value=output.length?['苏冰 Original · 独立图 01 / 批注 04 · '+key.slice(-64,-52),...output,pending.length?'未审 '+pending.join('、'):''].join('\n'):''
}
document.addEventListener('input',update);update();
el('copy').onclick=async()=>{const p=el('preview');try{await navigator.clipboard.writeText(p.value);el('status').textContent='已复制，请粘回对话'}catch{p.focus();p.select();el('status').textContent='已选中，请手动复制'}};
</script></html>"""


if __name__ == '__main__':
    page = build().encode()
    window.seal.publish(PUBLIC / 'review-04.html', page)
    print(window.seal.digest(page))
