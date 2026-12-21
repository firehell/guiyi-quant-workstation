"""Single local reply page. Embed only the already rendered public entry and calibration charts."""
from base64 import b64encode
from hashlib import sha256
from html import escape
import json

from scripts.research import subing_original_owner27 as owner
from scripts.research import subing_original_review08 as optional
from scripts.research import subing_original_structure27 as structure
from scripts.research.subing_original_batch6 import publish


PAGE = owner.ROOT / 'subing-original-evidence-27/public/review-12.html'
PARENT = '6475eac638f78a4c46704d8314deda2175bad92a4b9b85004b03bee28a196c19'
SEAL = 'cac27cb49ee0942afd2c0bcae521ac2fb72215bbcf449ffd5436c52e6b2e0c9e'
RECEIPT = 'e0c280161b326fd7a4cbf4889997b20d7c828e2fb3f0995b81dae32e11b98ae0'
RULES = (
    ('S5', '连续破前高能否跨周期用', '1 月 15 日焦煤 30 分钟空单，14:30 首破已减到 3 手，15:00 紧接着再破，未破均线。'
     '是否和 60 分钟一样再减 1 留 2？若再破时还有 2 手，怎么做？',
     ('再减 1 留 2，第三次全清', '再减 1 留 2，第三次留 1', '本次减 2 留 1', '本次全清')),
    ('B15', '多单二破与贴线', '4 月 14 日 10:15 你按贴线再减 1。若第二次收破前低但收盘明显还在均线上，'
     '中间只隔一根守住前低，余 3 手怎么处理？原来隔两根全清、隔四根以上再减 1，隔三根呢？'
     '也可备注贴线时以收盘数值还是下一根确认为准。', ()),
    ('P11', '60 分钟六根与日线三天', '1 月 22 日空单第六根 60 分钟线完成时浮亏 1,080 元，但前五根并非始终亏损。'
     '同根首次破前高，按时间全清还是只减 1 手？日线第三天打平、前两天曾赚时呢？若余仓打平但扣费后整笔亏，按哪个数？',
     ('看第六根和第三天当下的余仓浮盈亏', '看第六根和第三天当下的整笔扣费后盈亏', '要连续六根亏损或连续三天不盈利')),
    ('P12', '短周期是否强制平隔夜仓', '15 或 30 分钟管仓，临近 15:00 仍亏，但没有触发原来的减平仓条件。'
     '会继续持有还是定时清仓？若升到 60 分钟，六根从哪一根开始数？', ()),
    ('P13', '分时线和开盘区间', '12 月 10 日 13:40，焦煤收 1095。按交易日成交均价 1083.53，已高出 1%；'
     '午休后重新累计为 1090.45，未高出 1%。你说的重算只重算前 15 分钟区间，还是均价也重算？'
     '若不清楚算法，写看盘软件和线名即可。出区间看影线还是收盘？', ()),
    ('A21', '最近一档还是两档', '假设 15 分钟和 30 分钟都合格，60 分钟和日线没有交叉。按哪档管？'
     '如果先从 15 分钟开多，下一根才出现 30 分钟同向金叉，要等六根才交接吗？', ()),
    ('A22', '回踩之后是否加仓', '已开 4 手，回踩主管 EMA21 后收回线上。还要看到什么才算形成支撑？'
     '若加仓，一次加几手、最多几次？未固定可以直接注明。', ('只观察，暂不自动加仓',)),
    ('A23', '缩量时优先看什么', '焦煤 A4 斜率 +0.646、量比 90% 你等，J3 斜率 +0.448、量比 89% 你开。'
     '纯碱 U04 的尾根 15 分钟，前根 30 分钟，总量约 71%，每分钟约 142%。短尾主要看总量还是每分钟量？'
     '同为完整线时，如何看出缩量已经够用？可直接写逐图判断。', ()),
    ('A24', '零轴与空头复用范围', '针对同品种、同周期、同方向和零轴同侧，若新交点比已认可的近例更近，'
     '或比已认可的远例更远，是否可以沿用近远分类？只问位置，开仓另判。空头本周期 EMA21 斜率恰好为零时怎么做？', ()),
    ('A25', '日线走强时开空', 'U01 焦煤 60 分钟收 1800.5，EMA21 从 1876.79 降到 1869.85。'
     '前一日价格在上行日均线上，你仍然开空。此时看哪一档决定方向？哪些上级条件会拦住这笔空单？', ()),
)


def _select(name, options):
    return ('<select aria-label="' + escape(name) + '"><option value="">未审</option>' +
            ''.join('<option>' + escape(item) + '</option>' for item in options) + '</select>')


def build():
    folder = owner.ROOT / 'subing-original-independent-07/continuation' / PARENT / 'public'
    receipt = json.loads(owner.read(folder / '02.receipt.json', RECEIPT))
    if receipt['seal_sha256'] != SEAL:
        raise ValueError('REVIEW12_ENTRY')
    image = b64encode(owner.read(folder / '02.png', receipt['image_sha256'])).decode()
    source = owner.read(optional.PAGE, '606b85af35e93b253446cd7f01a0eb191c804f105419470dadb394d2cc740c19').decode()
    history = source[source.index('<article '):source.index('<footer')]
    if history.count('<article ') != 8:
        raise ValueError('REVIEW12_LEGACY')
    rules = ''.join(f'<article data-id="{code}"><h2><small>{code}</small> {title}</h2><p>{detail}</p>'
                    + (_select(code, choices) if choices else '')
                    + f'<textarea rows="2" placeholder="写判断或补充，留空跳过" aria-label="{code} 备注"></textarea></article>'
                    for code, title, detail, choices in RULES)
    rules += ''.join(f'<article class="chart" data-id="{code}"><h2><small>{code}</small> {title}</h2>'
                     f'<p>{detail}</p><img src="{image}" alt="{code} {title}">'
                     + _select(code, ('认可图中标注及确认时点', '不认可', '不确定'))
                     + f'<textarea rows="2" placeholder="可选补充" aria-label="{code} 备注"></textarea></article>'
                     for code, title, detail, image in structure.cards())
    controls = ''.join(f'<label>{name}{_select(name, choices)}</label>' for name, choices in (
        ('交点 +2.5819', ('算近零', '偏远', '不确定')),
        ('实量 18,488 手', ('开多', '先观察', '放弃这次机会', '不确定')),
        ('仅改为等量 7,616 手', ('开多', '先观察', '放弃这次机会', '不确定'))))
    tag = sha256((SEAL + RECEIPT + controls + rules + history).encode()).hexdigest()[:12]
    return (TEMPLATE.replace('@ENTRY@', image).replace('@CONTROLS@', controls).replace('@RULES@', rules)
            .replace('@NUM@', str(rules.count('<article ')))
            .replace('@EXTRA@', history).replace('@TAG@', tag).replace('@OLD@', optional.TAG)
            .replace('@SEAL@', SEAL[:12])).encode()


TEMPLATE = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>苏冰 Original · 批注 12</title>
<style>
*{box-sizing:border-box}body{margin:20px auto;padding:0 14px 98px;max-width:1110px;background:#edf3f5;
color:#143242;font:16px/1.6 system-ui}section,article,details,header{background:white;border-radius:14px;
padding:18px;margin:12px 0}header{color:#fff;background:#143948}header p{color:#deedee}
h1,h2,p{margin:4px 0 9px}h1{font-size:24px}h2{font-size:18px}p{color:#405a67}small{color:#00716a}
label{display:inline-block;margin:4px 12px 6px 0}img{display:block;width:100%;height:auto}
select,textarea,input,button{font:inherit;border-radius:8px;border:1px solid #abc3c9;background:white;color:inherit;
padding:8px;max-width:100%}textarea{display:block;width:100%;margin-top:8px}#first select{display:block;width:100%}
button,summary{cursor:pointer;font-weight:600}button{background:#006d65;color:white;border:none;padding:9px 16px}
button:disabled{opacity:.5}#export{position:fixed;bottom:0;left:0;right:0;display:flex;justify-content:center;
align-items:center;gap:16px;background:white;padding:12px;box-shadow:0 -3px 12px #152d4014}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:0 14px}.chart{grid-column:1/-1}
#legacy article{padding:8px 0;border-top:1px solid #dce5e8}
#legacy input{width:min(396px,100%)}a{color:#006d65}#msg{font-size:14px}
@media(max-width:700px){.grid{display:block}label,select{width:100%}#export{gap:8px;font-size:13px}article,section{padding:12px}
#msg:empty{display:none}button{padding:9px 10px}#export button{white-space:nowrap}}
</style>
<header><h1>苏冰 Original · 批注 12</h1><p>先看一张独立图，再集中确认规则。可以跳过未定项，最后一次复制回对话。草稿只存在本机。</p></header>
<section id="first"><small>01　独立图 02 · 已封存 @SEAL@</small><h2>4 月 15 日 10:00　焦煤 JM2605 · 15 分钟</h2>
<p>假设此时空仓。只看图中已完成的行情。实量决定是否继续跟踪，等量是对照。</p>
<img src="data:image/png;base64,@ENTRY@" alt="4 月 15 日 10:00 焦煤 15 分钟完整题图">
@CONTROLS@<label><input type="checkbox" id="seen" style="width:auto"> 之前看过后续行情或答案</label></section>
<details id="main"><summary>02　规则校准 · @NUM@ 项，含两张形态图</summary><p>这里只补充判断依据，不计入独立盲验。可直接写备注。</p>
<div class="grid">@RULES@</div></details>
<details id="legacy"><summary>03　可选补充 · 批注 08 中仍未答的 8 张图</summary>
<p>已答的 L1–L3、U01–U06 和 K01–K08 不用再填。下方是另一组历史校准图，分别假设空仓。5 分钟用 SMA21，30 分钟用 EMA21。</p>
@EXTRA@</details>
<section id="summary"><h2>回传内容</h2><textarea id="out" readonly rows="6" aria-label="汇总"></textarea></section>
<div id="export"><a href="#summary" id="count"></a><button disabled id="copy">复制本批</button><span id="msg" role="status"></span></div>
<script>
const el=id=>document.getElementById(id), fields=[...document.querySelectorAll('select,textarea:not([readonly]),input')];
const key='original12-@TAG@', val=n=>n.type==='checkbox'?n.checked:n.value.trim();
try{const draft=JSON.parse(localStorage.getItem(key));if(draft?.length===fields.length)
fields.forEach((f,i)=>{if(f.type==='checkbox')f.checked=draft[i]===true;else f.value=draft[i]})}catch{}
function update(){
 const first=[...el('first').querySelectorAll('select')].map(val), seen=el('seen').checked;
 const sections=[], rules=[], old=[];
 if(first.some(Boolean)||seen)sections.push('苏冰 Original · 独立图 02 · @SEAL@\n'+
 first.map((v,i)=>'[N'+(i+1)+'] '+(v||'未审')).join('\n')+(seen?'\n[已见] 是':''));
 for(const n of el('main').querySelectorAll('article')){
 const values=[...n.querySelectorAll('select,textarea')].map(val).filter(Boolean);
 if(values.length)rules.push('['+n.dataset.id+'] '+values.join(' ｜'))}
 if(rules.length)sections.push(['苏冰 Original · 批注 12 · 历史校准 · @TAG@',...rules].join('\n'));
 for(const n of el('legacy').querySelectorAll('article')){
 const [a,b,c]=[...n.querySelectorAll('select,input')].map(val);
 if(a||b||c)old.push('['+n.dataset.id+'] '+(a||'交点未审')+'｜'+(b||'实量未审')+'｜'+c)}
 if(old.length)sections.push(['苏冰 Original · 批注 08 · 历史校准 · @OLD@',...old].join('\n'));
 el('out').value=sections.join('\n\n');el('copy').disabled=!sections.length;
 el('count').textContent='独立图 '+first.filter(Boolean).length+'/3 · 规则 '+rules.length+'/@NUM@ · 补图 '+old.length+'/8';
 el('msg').textContent='';
 try{localStorage.setItem(key,JSON.stringify(fields.map(n=>n.type==='checkbox'?n.checked:n.value)))}catch{el('msg').textContent='仅本页保留'}
}
document.addEventListener('input',update);window.addEventListener('pageshow',update);update();
el('copy').onclick=async()=>{try{await navigator.clipboard.writeText(el('out').value);el('msg').textContent='已复制'}
catch{el('out').select();el('msg').textContent='已选中，请手动复制'}};
</script></html>"""


if __name__ == '__main__':
    content = build()
    PAGE.parent.mkdir(exist_ok=True, parents=True)
    if not PAGE.exists():
        publish(PAGE, content)
    if PAGE.read_bytes() != content:
        raise ValueError('REVIEW12_CHANGED')
    print(sha256(content).hexdigest(), PAGE)
