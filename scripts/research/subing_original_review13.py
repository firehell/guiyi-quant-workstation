"""One local reply, with the blinded position separate from retrospective rule checks."""
from hashlib import sha256
from html import escape
import json
import re

from scripts.research import subing_original_owner28 as owner
from scripts.research import subing_original_holding28 as holding
from scripts.research.subing_original_batch6 import publish

PAGE = owner.intake.ROOT / 'subing-original-evidence-28/public/review-13.html'
SEAL = '0b799539a0e96fd4d9d6169ebf170301f5c8d5fe20fe762431bb711c64d9d8a4'
RECEIPT = '271bae502eb6e28c8eadd441ce8bf77d4366e81de8da90af2d92184d3b59040c'
RULES = (
    ('B16', '多单两次破前低，中间只隔一根',
     '这里特指第二次收盘明显高于主管 EMA21，排除贴线。已从 4 手减到 3 手，中间只有一根守住前低，这次怎么做？',
     ('再减 1 手留 2 手', '全平剩余 3 手', '另看形态')),
    ('A26', '两档同时合格，由谁管仓',
     '15 和 30 分钟同刻都满足开多，60 分钟和日线没有信号。只开一笔时，前低和均线按哪档退出？若 30 分钟晚一根才给信号，请备注是否仍等六根。',
     ('30 分钟管理', '15 分钟先管，六根后交接', '两档都管，请备注先后')),
    ('A27', '开空时，哪条均线会拦住交易',
     'U01 的 60 分钟收盘低于本周期 EMA21，前一日收盘高于日线 EMA21。你已改判不开空。这个日线限制也适用于 5、15、30 分钟开空吗？',
     ('所有周期的空单都看日线', '只对 60 分钟开空有此限制', '看相邻上级，请备注周期')),
    ('P14', '短周期亏损仓，几点检查',
     '1 月 22 日给定的 30 分钟空单余 3 手。14:50、14:55 都浮亏 720 元，14:58 浮亏 900 元。收盘前在哪个时点检查？若有其他时点或持续检查，请备注。',
     ('14:50', '14:55', '14:58', '进入尾盘后持续检查')),
    ('T6', '升到 60 分钟，亏损期限从哪根起算',
     '交接后开始看第一根完整 60 分钟线，这一点已确认。六根后仍亏全清的计数，也从这里开始吗？',
     ('接手后首根完整 60 分钟线算第一根', '从最初开仓起累计 60 分钟线')),
    ('P15', '一天一次的区间，怎样算突破',
     '有夜盘的交易日，草案按夜盘开盘后首 15 分钟定高低，午休不重算。43 天中有 25 天，影线与收盘首次越界时间不同。你认哪种突破？请备注看哪个周期、在区间多久算无力。',
     ('影线越界就算', '收盘越界才算', '按日盘 09:00 起算，请备注判据')),
    ('P16', '分时均价用哪条线',
     '已按交易日连续累计。你平时看的分时线是成交额折算的成交均价，还是分钟收盘价的算术平均？不清楚公式时，写软件名和线名即可。',
     ('成交均价，按成交量加权', '分钟收盘价的累计平均', '只认软件显示，请备注')),
)


def _question(code, title, detail, options, image=None):
    picture = f'<img alt="{escape(title)}" src="{image}">' if image else ''
    return (f'<article data-id="{code}" class="{"chart" if image else ""}">'
            f'<h2><small>{code}</small>　{escape(title)}</h2><p>{escape(detail)}</p>{picture}'
            + owner.review._select(code, options)
            + f'<textarea rows="2" aria-label="{code} 补充" placeholder="其他判断或补充，可只写文字"></textarea></article>')


def _blind(number=1, seal=SEAL, receipt_hash=RECEIPT):
    folder = owner.follow.OUTPUT / owner.OPENING.digest / 'public'
    receipt = json.loads(owner.intake.read(folder / f'{number:04d}.receipt.json', receipt_hash))
    if receipt['seal'] != seal:
        raise ValueError('REVIEW13_SEAL')
    public = owner.intake.read(folder / f'{number:04d}.html', receipt['page']).decode()
    body, = re.findall(r'(<h1>.*?</h1>\s*<p>.*?</p>\s*<img [^>]+>)', public)
    return body


def build():
    cards = holding.cross_cards()
    if tuple(card['code'] for card in cards) != ('S8', 'S9'):
        raise ValueError('REVIEW13_CARDS')
    cross = ''.join(_question(c['code'], c['title'], c['detail'], (
        '算背离，减 1 手', '算背离，全部清仓', '普通反叉，减 1 手', '继续持有，请备注是否算背离'),
        c['image']) for c in cards)
    fields = ''.join(_question(*row) for row in RULES)
    form = _blind() + ('<p>按你的入场判断，10:01 模拟开多 4 手，成交价 1079。这根完成后怎样处理？'
                        '减仓请写手数，若收破前低请注明次数。</p>'
                        + owner.review._select('持仓操作', ('继续持有', '减 1 手', '减 2 手', '全部清仓', '其他，见备注'))
                        + '<textarea aria-label="持仓原因" rows="2" placeholder="写判断或原因，可以只填这里"></textarea>'
                        '<label><input id="seen" type="checkbox"> 我已看过这根之后的走势或模型答案</label>')
    return compose(batch='13', step='01', name='首根持仓', clock='10:15', seal=SEAL, receipt=RECEIPT,
                   form=form, cross=cross, fields=fields, chart_title='两张历史图 · 空单遇到低位金叉',
                   rule_title='七项规则 · 减仓、周期与盘尾纪律')


def compose(*, batch, step, name, clock, seal, receipt, form, cross, fields, chart_title, rule_title, extra=''):
    css = owner.review.TEMPLATE.split('<style>')[1].split('</style>')[0]
    tag = sha256((receipt + form + cross + fields + extra).encode()).hexdigest()[:12]
    values = dict(BATCH=batch, STEP=step, NAME=name, CLOCK=clock, SEAL=seal[:12], BLIND=form, CROSS=cross,
                  FIELDS=fields, CHART_TITLE=chart_title, RULE_TITLE=rule_title, CSS=css, TAG=tag,
                  COUNT=str((cross + fields + extra).count('<article ')))
    values['EXTRA'] = f'<details><summary>04　近零判断 · 两张焦煤 15 分钟金叉图</summary>{extra}</details>' if extra else ''
    return re.sub(r'@([A-Z_]+)@', lambda m: values[m.group(1)], TEMPLATE).encode()


TEMPLATE = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>苏冰 Original · 批注 @BATCH@</title><style>@CSS@
small{font-weight:bold}#first{border-top:5px solid #008675}select{max-width:100%}
#main{padding:0;background:transparent}details{margin-top:22px}summary{padding:6px}
#main article{margin-top:8px;border:1px solid #d8e3e5}#main .grid{grid-template-columns:repeat(2,minmax(0,1fr))}
#out{font-size:15px;line-height:1.6;background:#f6f9fa}#first img{margin:18px 0}
@media(max-width:700px){body{padding:0 9px 110px}h1{font-size:20px}summary{padding:0}details{padding:10px}}
</style>
<header><h1>苏冰 Original · 批注 @BATCH@</h1><p>先独立判断持仓，再看历史图和规则。未定项可留空，最后复制一次贴回对话。</p></header>
<section id="first"><small>01　独立图 02 · @NAME@ · 已封存 @SEAL@</small>@BLIND@</section>
<section id="main">
<details><summary>02　@CHART_TITLE@</summary>
<p>以下是已开放的历史校准图。请按每张图的管理周期判断，交点由紫圈标出。</p>@CROSS@</details>
<details><summary>03　@RULE_TITLE@</summary><div class="grid">@FIELDS@</div></details>@EXTRA@</section>
<section id="summary"><h2>回传内容</h2><p>下方仅列出已填项。草稿保留在本机浏览器。</p><textarea id="out" readonly rows="7" aria-label="回传预览"></textarea></section>
<div id="export"><a href="#summary" id="count"></a><button disabled id="copy">复制本批</button><span id="msg"></span></div>
<script>
const el=id=>document.getElementById(id), all=[...document.querySelectorAll('select,textarea:not([readonly]),input')];
const key='subing-@BATCH@-@TAG@', value=n=>n.type==='checkbox'?n.checked:n.value.trim();
try{const draft=JSON.parse(localStorage.getItem(key));if(draft?.length===all.length)
all.forEach((f,i)=>{if(f.type==='checkbox')f.checked=draft[i]===true;else f.value=draft[i]})}catch{}
const answer=n=>[...n.querySelectorAll('select,textarea')].map(value).filter(Boolean).join(' ｜');
function update(){
 const sections=[], rules=[], a=answer(el('first')),seen=el('seen').checked;
 if(a||seen)sections.push('苏冰 Original · 独立图 02 · 持仓 @STEP@ · @SEAL@\n[@CLOCK@] '+(a||'未审')+(seen?'\n[已见] 是':''));
 for(const card of el('main').querySelectorAll('article')){
 const s=answer(card);if(s)rules.push('['+card.dataset.id+'] '+s)}
 if(rules.length)sections.push(['苏冰 Original · 批注 @BATCH@ · 历史校准 · @TAG@',...rules].join('\n'));
 el('out').value=sections.join('\n\n');el('copy').disabled=!sections.length;
 el('count').textContent='持仓 '+(a?1:0)+'/1 · 校准 '+rules.length+'/@COUNT@';el('msg').textContent='';
 try{localStorage.setItem(key,JSON.stringify(all.map(value)))}catch{el('msg').textContent='仅本页保留'}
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
        raise ValueError('REVIEW13_CHANGED')
    print(sha256(content).hexdigest(), PAGE)
