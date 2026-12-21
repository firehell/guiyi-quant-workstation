"""Render only sealed, previously opened JM calibration charts, without predictions."""
from decimal import Decimal
from hashlib import sha256
import json

from scripts.research import subing_original_transfer17 as run
from scripts.research.subing_original_short_review import svg_chart, time_text

SHA = '84bee196a2a8262f776bcc7fe4c01bf56a416490724d2e4fe8d74cf7c1e6ac2c'
PAGE = run.OUT / 'public/review-07.html'


def question(key, text, options):
    buttons = ''.join(f'<label><input type="radio" name="{key}" value="{s}"><span>{s}</span></label>'
                      for s in options)
    return f'<fieldset><legend>{text}</legend><div>{buttons}</div></fieldset>'


def card(number, facts, chart):
    name = f'J{number}'
    bars = [dict(row, ema21=row['ema'], histogram=row['hist']) for row in chart['context']]
    last = bars[-1]
    day = ''.join(f"<span>{r['trading_day'][5:]}　{float(r['close']):g} / {float(r['ema']):.2f}</span>"
                  for r in chart['daily_context'])
    height = Decimal(facts['cross']['height_points'])
    current, prior = (int(Decimal(facts[k])) for k in ('actual_volume', 'previous_volume'))
    quantities = [('实量', current)] + [(f'{p}%', (p * prior + 50) // 100) for p in (95, 97, 99, 100)]
    signals = question(name + '-交点', f'金叉交点 {height:+.3f}', ['近零', '偏远', '无法判断'])
    for label, q in quantities:
        signals += question(f'{name}-{label}-{q}手', f'{label}　{q:,} 手 · {100*q/prior:.4f}%',
                            ['开多', '观察', '不开', '无法判断'])
    return f"""<article data-stamp="{time_text(last)}"><h2>{name}　{time_text(last)}　<span>JM2605 · 15 分钟</span></h2>
    <div class="grid"><div><img src="{svg_chart(bars)}" alt="截至信号完成时的 28 根 K 线、EMA21、MACD 和成交量">
    <p>此前三个交易日　收盘 / 日线 EMA21</p><div class="daily">{day}</div></div>
    <div>{signals}<label>补充理由（可留空）<textarea rows="2" name="{name}-备注"></textarea></label></div></div>
    </article>"""


def build():
    data = json.loads(run.read(run.LOCK, SHA))
    cards = []
    for i, (stamp, chart) in enumerate(sorted(data['visible'].items()), 1):
        record = data['forecasts'][stamp]
        if (sha256(run.encoded(chart)).hexdigest() != record['prefix_sha256']
                or stamp != chart['cutoff'] or stamp != chart['context'][-1]['bar_end']):
            raise ValueError('TRANSFER17_VISIBLE_PREFIX')
        cards.append(card(i, record['facts'], chart))
    return TEMPLATE.replace('@CARDS@', ''.join(cards)).replace('@LOCK@', SHA[:12]).encode()


TEMPLATE = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>苏冰 Original · 批注 07</title>
<style>
*{box-sizing:border-box}body{margin:auto;background:#eff4f5;font:15px/1.5 system-ui;color:#15394b}
main{max-width:1310px;margin:auto;padding:12px}
header,article,footer{background:white;padding:clamp(12px,2vw,24px);margin:12px 0;border-radius:14px}
h1,h2,p{margin:0 0 10px}h1{font-size:22px}h2{font-size:19px}h2 span,p,.daily{color:#4a6572}
.grid{display:grid;grid-template-columns:minmax(0,1fr) 333px;gap:22px}
img,textarea{width:100%}textarea{padding:9px;font:inherit;border:1px solid #aabec4;border-radius:8px}
.daily,fieldset div{display:flex;gap:5px;flex-wrap:wrap;justify-content:space-between}
fieldset{border:none;padding:0;margin:0 0 9px;min-width:0}legend{font-weight:600;padding:0 0 3px}
fieldset label{flex:auto;position:relative}input{position:absolute;opacity:0}
fieldset span,button{display:block;border-radius:7px;background:#edf3f5;padding:6px 5px;font:inherit;
text-align:center;cursor:pointer;border:none;color:inherit}
input:checked+span,#copy{background:#006c62;color:white}input:focus-visible+span{outline:2px solid #168bce}
button:disabled{opacity:.4}footer div{display:flex;gap:12px;flex-wrap:wrap;align-items:center}
@media(max-width:960px){.grid{display:block}.daily{margin-bottom:14px}main{padding:5px}body{font-size:14px}}
</style>
<main><header><h1>苏冰 Original · 批注 07　焦煤金叉</h1>
<p>已开放历史图校准 · 北京时间 · @LOCK@　<a href="#return">查看已答</a></p>
请先看交点，再判断实量。其余四档仅替换本根成交量，按前一根的比例取整。图中成交量始终为实量。
可只答部分题，留白不计。以下三图与独立盲验分开。</header>
@CARDS@
<footer id="return"><h2>一次回传</h2>
<p>把已填内容复制回对话即可。页面不联网，不自动提交。</p>
<textarea id="out" aria-label="批注汇总" rows="6" readonly></textarea>
<div><button id="copy" disabled>复制已答</button><button id="clear">清空本页</button>
<span id="status" role="status"></span></div></footer></main>
<script>
const key='jm07-@LOCK@', fields=[...document.querySelectorAll('[name]:is(input,textarea)')];
const el=id=>document.getElementById(id);
let saved=true;
try{
 const old=JSON.parse(localStorage.getItem(key)||'{}');
 for(const x of fields)if(x.type==='radio')x.checked=x.value===old[x.name];else x.value=old[x.name]||'';
}catch{saved=false}
function collect(){
 const answers={}, lines=[];
 for(const x of fields){
  if(x.type==='radio'?!x.checked:!x.value.trim())continue;
  answers[x.name]=x.value;
  lines.push('['+x.name+' '+x.closest('article').dataset.stamp+'] '+x.value.trim());
 }
 try{localStorage.setItem(key,JSON.stringify(answers))}catch{saved=false}
 el('out').value=lines.length?['苏冰 Original · 批注 07 · 历史校准 · @LOCK@',...lines].join('\n'):'';
 el('copy').disabled=!lines.length;
 el('status').textContent=saved?'':'浏览器未保存，请在离开前复制';
}
fields.forEach(x=>x.oninput=collect);
el('clear').onclick=()=>{if(confirm('清空批注 07 的所有选择和备注？')){
 for(const x of fields)if(x.type==='radio')x.checked=false;else x.value='';collect()}};
el('copy').onclick=async()=>{try{await navigator.clipboard.writeText(el('out').value);
 el('status').textContent='已复制'}catch{el('out').select();el('status').textContent='已选中，请手动复制'}};
collect()
</script></html>"""


if __name__ == '__main__':
    print(run.seal(PAGE, build()))
