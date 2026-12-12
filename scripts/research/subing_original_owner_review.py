"""One offline export for the two sealed public pages and optional rule notes."""
from hashlib import sha256
from html import escape
from pathlib import Path

from scripts.research.subing_original_batch6 import publish

ROOT = Path(__file__).resolve().parents[2] / 'output'
OUTPUT = ROOT / 'subing-original-shared-12/public/review.html'
PAGES = (
    ('subing-original-independent-07/public/review-04.html',
     '85a0ad0a4d97b93aec09ff33db1ad9c54ae8e6f70132131856cd4fc3c6268626'),
    ('subing-original-short-09/public/review-05.html',
     'bc43824d7f32c4a4578ea9c5c87304c18a9717455776aa82d22eb99661e55b1b'),
)


def build():
    page = TEMPLATE
    for index, (name, checksum) in enumerate(PAGES):
        raw = (ROOT / name).read_bytes()
        if sha256(raw).hexdigest() != checksum:
            raise ValueError('PUBLIC_QUESTION_PAGE_CHANGED')
        page = page.replace(f'@PAGE{index}@', escape(raw.decode(), quote=True))
    return page.encode()


TEMPLATE = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; frame-src 'self' about:; img-src data:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>苏冰 Original · 一次回传</title>
<style>
*{box-sizing:border-box}body{margin:0;font:15px/1.6 system-ui,sans-serif;background:#f1f5f5;color:#163642}
body{height:100dvh;display:flex;flex-direction:column}nav{display:flex;flex-wrap:wrap;align-items:center;
gap:6px;padding:10px max(12px,calc((100vw - 1320px)/2));background:#153340}
button{cursor:pointer;border:0;border-radius:9px;font:inherit;font-weight:600;padding:8px 13px;
color:#e8f2f3;background:#2a4955}button[aria-pressed=true],button:hover{color:#103c39;background:#b6eddb}
button:disabled{opacity:.5;cursor:default}nav strong{margin-right:auto;color:white;padding:0 12px 0 0}
iframe,main{border:0;flex:1 1 auto;min-height:0;width:100%;overflow:auto}
section{max-width:960px;margin:14px auto;padding:clamp(14px,3vw,28px);border-radius:16px;
border:1px solid #d5e2e3;background:white}p{margin:6px 0;color:#4d6672}h1{font-size:22px;margin:0}
textarea{display:block;padding:10px;font:inherit;width:100%;resize:vertical;border:1px solid #baced0;
border-radius:10px;margin:7px 0 14px}label{display:block;font-weight:620;margin:20px 0 0}
#copy{background:#00695b;color:white}#hint{padding:7px 14px;font-size:14px;color:#244753;
border-bottom:1px solid #d8e4e6;background:white}#status{margin-left:12px;color:#09685d}
[hidden]{display:none!important}@media(max-width:680px){nav strong{display:none}nav{padding:7px 6px;
gap:4px}nav button{font-size:13px;padding:8px 6px;flex:1;white-space:nowrap}#hint{font-size:13px}}
</style>
<nav aria-label="批注分组"><strong>苏冰 Original</strong>
<button>① 焦煤</button><button>② 空头</button><button>③ 规则</button><button>④ 汇总</button></nav>
<div id="hint" role="status"></div>
<iframe id="jm" title="焦煤独立题及规则批注 04" srcdoc="@PAGE0@"></iframe>
<iframe id="short" title="空头历史对照 05" hidden srcdoc="@PAGE1@"></iframe>
<main id="summary" hidden><section><h1>本次回传</h1>
<p>只汇总已填内容。空头图只收录已确认或明确跳过的题。核对后复制到对话，页面没有自动提交功能。</p>
<textarea id="text" aria-label="全部已答内容" rows="9" readonly></textarea>
<button id="copy" disabled>复制全部已答内容</button><span id="status" role="status"></span></section>
<section><h1>可选补充 · 批注 06</h1><p>下列问题用于校准，不计入盲验。能确定的写一句即可，拿不准的留空。</p>
<label for="A16">A16　上级均线与 15 分钟信号冲突，哪种情况会阻止开仓？</label>
<p>1 月 30 日 A9 你会开多，当时 30 分钟价格仍在均线下。若换成 60 分钟在均线下，或两个周期都在下方，你怎么判断？</p>
<textarea id="A16" rows="2"></textarea>
<label for="A17">A17　多个周期同时或先后给信号，你会怎么选？</label>
<p>15、30、60 分钟和日线各自都合格时，同向开几笔、按哪一档管仓？若出现反向交叉，空仓和已有仓位时分别怎么处理？</p>
<textarea id="A17" rows="2"></textarea>
<label for="B14">B14　两次收破前低隔得较远，或已经换了管理周期，还算第二次吗？</label>
<p>同一笔多仓，第一次已减过，隔四根以上再破怎么做？交给 30 或 60 分钟后，如何计数与处理首次、再次收破？</p>
<textarea id="B14" rows="2"></textarea>
<label for="A18">A18　近零和小幅缩量，哪些判断可以跨图复用？</label>
<p>焦煤 15 分钟 A9 与 A15 的 99% 开、97% 等只对该图成立。换一张图，你通常还会看什么来判断量够不够、交点够不够近？若只能逐图判断也请注明。</p>
<textarea id="A18" rows="2"></textarea></section></main>
<script>
'use strict';
const el=id=>document.getElementById(id), tabs=[...document.querySelectorAll('nav button')];
const frames=[el('jm'),el('short')], fields=[...document.querySelectorAll('section textarea:not([readonly])')];
const key='subing-owner-06-v1', hints=[
'只填这一张也可以。按实际量开多后，下一根会另行封存。填完可直接去汇总。',
'按图逐张确认，跳过会保留未审。可随时去汇总，未确认的当前图不计入。',
'仅作规则校准。已审答案不必重复填写。汇总页另有四项可选补充。',
'原页已答过的题可直接用原页回传。这个页面单独保存进度，请勿重复作答。'];
let ready=false, saved=true;
try{let draft=JSON.parse(localStorage.getItem(key)||'{}');for(const box of fields)box.value=draft[box.id]||''}catch{saved=false}
function collect(){
 const parts=frames.map(f=>f.contentDocument.getElementById('preview').value).filter(Boolean);
 const notes=fields.filter(f=>f.value.trim()).map(f=>'['+f.id+'] '+f.value.trim());
 if(notes.length)parts.push(['苏冰 Original · 批注 06 · 规则校准',...notes].join('\n'));
 el('text').value=parts.join('\n\n'); el('copy').disabled=!parts.length;
 el('status').textContent=saved?'':'仅本页，离开前请复制';
}
for(const box of fields)box.oninput=()=>{
 try{localStorage.setItem(key,JSON.stringify(Object.fromEntries(fields.map(b=>[b.id,b.value]))))}catch{saved=false}
 collect()
};
function view(i){
 if(!ready)return;
 tabs.forEach((t,k)=>t.setAttribute('aria-pressed',String(k===i)));
 el('hint').textContent=hints[i];
 const doc=frames[0].contentDocument, notes=doc.getElementById('notes');
 notes.hidden=i!==2;notes.open=i===2;
 for(const item of doc.querySelectorAll('main > :not(#notes)'))item.hidden=i===2||item.matches('h2,#preview,h2+p');
 frames[0].hidden=i!==0&&i!==2;frames[1].hidden=i!==1;el('summary').hidden=i!==3;
 if(i===3){collect();el('summary').scrollTop=0}
}
tabs.forEach((t,i)=>{t.disabled=true;t.onclick=()=>view(i)});
window.addEventListener('load',()=>{
 if(!frames.every(f=>f.contentDocument?.getElementById('preview'))){
 el('hint').textContent='本浏览器未加载本地图，请使用原批注页面。';return}
 const doc=frames[0].contentDocument;doc.querySelector('footer').hidden=true;
 doc.querySelector('main > p').textContent='只按已完成的行情判断。可切换分组，最后统一复制。';
 const d=frames[1].contentDocument;d.getElementById('copy').hidden=true;
 d.getElementById('notice').textContent='请到顶部「④ 汇总」统一复制。';
 ready=true;tabs.forEach(t=>t.disabled=false);view(0);
});
el('copy').onclick=async()=>{
 const p=el('text');try{await navigator.clipboard.writeText(p.value);el('status').textContent='已复制，请粘回对话'}
 catch{p.focus();p.select();el('status').textContent='已选中，请手动复制'}
};
</script></html>"""


if __name__ == '__main__':
    result = build()
    if not OUTPUT.exists():
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        publish(OUTPUT, result)
    if OUTPUT.read_bytes() != result:
        raise ValueError('OWNER_REVIEW_ARCHIVE_CHANGED')
    print(sha256(result).hexdigest(), OUTPUT)
