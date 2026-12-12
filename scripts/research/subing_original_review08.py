"""Optional historical calibration for all research hits, with no link to blind intake."""
from base64 import b64decode, b64encode
from collections import deque
from decimal import Decimal as D
from hashlib import sha256
from html import escape

from scripts.research import subing_original_protection21 as audit
from scripts.research.subing_original_short_review import svg_chart, TZ
from scripts.research.subing_original_batch6 import publish

PAGE = audit.OUT / 'public/review-08.html'
TAG = sha256((audit.FIVE_REPORT + audit.THIRTY_REPORT + audit.PLAN_SHA).encode()).hexdigest()[:12]


def _chart(rows, basis):
    header, encoded = svg_chart(rows).split(',', 1)
    body = b64decode(encoded, validate=True)
    if body.count(b'EMA21') != 1:
        raise ValueError('REVIEW08_MA_LABEL')
    return header + ',' + b64encode(body.replace(b'EMA21', basis.encode())).decode()


def _stamp(t):
    return t.astimezone(TZ).strftime('%Y-%m-%d %H:%M')


def cards():
    five, thirty = audit.five, audit.thirty
    fast, slow = audit._reports()
    near = {(e['contract'], audit.DT(e['end']), '5m'): e for e in fast['events']
            if e['action']['research'] == 'OPEN_SHORT'}
    near.update({(e['identity'][0], audit.DT(e['identity'][1]), '30m'): e for e in slow['death_events']
                 if not e['exclusion'] and e['verdict']['research'] == 'OPEN_SHORT'})
    first = five.load()
    second, digest = thirty.capture.load()
    market = audit._by_day(first, second)
    occupied = five._public_overlap()
    rendered = []
    for cohorts in (five.cohorts(first), thirty.cohorts(second, digest)):
        for _, tape, _ in cohorts:
            rows = deque(maxlen=48)
            for b, owned in tape:
                if not owned:
                    continue
                d, c, f = str(b.trading_day), b.contract, b.frequency
                raw = market[d, c][f]
                slot = next(r for r in raw if audit.DT(r[0]) == b.end)
                if (c, b.end) in occupied:
                    rows.clear()
                    continue
                rows.append(dict(bar_end=b.end.isoformat(), open=slot[2], high=slot[3], low=slot[4], close=slot[5],
                                 volume=slot[6], ema21=b.average, dif=b.dif, dea=b.dea,
                                 histogram=2*(D(str(b.dif))-D(str(b.dea)))))
                event = near.pop((c, b.end, f), None)
                if event is None:
                    continue
                info = event['market']
                upper, last = info['upper'], info['upper_previous']
                verdict = event['action'] if f == '5m' else event['verdict']
                if (len(rows) < 2 or audit.DT(upper['end']) >= b.end or upper['contract'] != c
                        or last['contract'] != c or audit.DT(last['end']) >= audit.DT(upper['end'])
                        or info['current']['end'] != rows[-1]['bar_end']
                        or audit.DT(rows[-2]['bar_end']) != b.previous_end):
                    raise ValueError('REVIEW08_PANEL')
                basis = 'SMA21' if f == '5m' else 'EMA21'
                label = '15 分钟' if f == '5m' else '日线'
                extra = '跨休市，前一根结束于 ' + _stamp(b.previous_end) if (
                    (b.end-b.previous_end).total_seconds() > int(f[:-1])*60) else ''
                rendered.append(dict(contract=c, frequency=f, at=_stamp(b.end), upper_time=_stamp(audit.DT(upper['end'])),
                    basis=basis, label=label, upper=D(upper['average']), last=D(last['average']), price=D(upper['close']),
                    dif=upper['dif'], dea=upper['dea'], height=D(verdict['height']), high=D(verdict['prior_high']),
                    ratio=b.volume / D(rows[-2]['volume']), note=extra, image=_chart(list(rows), basis)))
    if near or len(rendered) != 8:
        raise ValueError('REVIEW08_INCOMPLETE')
    return sorted(rendered, key=lambda r: (r['frequency'] != '5m', r['at']))


def build(items):
    panels = []
    for i, item in enumerate(items, 1):
        c, f, t = item['contract'], item['frequency'], item['at']
        marker = f'K{i}  {c}  {f}  {t}'
        panels.append(f"""<article data-id="{escape(marker)}"><h2>{marker}</h2>
<p>死叉交点 {item['height']:+.3f}　量比 {item['ratio']:.3f}　已确认局部前高 {item['high']:.1f}</p>
<p>{item['label']}背景截至 {item['upper_time']}　收 {item['price']:.1f}　{item['basis']}
 {item['last']:.2f} → {item['upper']:.2f}　DIF / DEA {item['dif']:.2f} / {item['dea']:.2f}</p>
<strong>{escape(item['note'])}</strong>
<img src="{item['image']}" alt="{escape(marker)} 行情与指标">
<label>交点 <select><option value="">未审</option><option>近零</option><option>偏远</option><option>不确定</option></select></label>
<label>实量 <select><option value="">未审</option><option>开空</option><option>先观察</option><option>放弃</option><option>不确定</option></select></label>
<input placeholder="可选备注，如量比不可比、保护前高不适用" aria-label="{i}备注"></article>""")
    return ("""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>焦煤空头 · 历史校准 08</title><style>
body{background:#edf3f4;color:#173c46;max-width:960px;margin:20px auto;padding:0 14px;font:16px/1.55 system-ui}
article,header,footer{background:white;padding:18px;border-radius:12px;margin-bottom:14px}
img{display:block;width:100%}h1,h2{font-size:20px;margin:0}p{margin:5px 0}strong{color:#a55416}
input,select,button,textarea{font:inherit;background:white;border:1px solid #afc6cc;padding:7px;border-radius:6px}
label{display:inline-block;margin:4px 12px 6px 0}input{width:min(95%,400px)}textarea{display:block;width:96%}
button{margin:10px 8px 0 0;color:white;background:#075c61}a{color:#075c61}</style>
<header><h1>焦煤空头 · 历史校准 08</h1>
<p>这 8 张图都触发了研究开空条件。请按自己的习惯标注交点和实量动作，可以只标有分歧的图。未填保留未审。</p>
<p>每图假设空仓，时间为北京时间。5 分钟课例用 SMA21，30 分钟用 EMA21。上级取严格在先的完成线。图中不含后续价格。</p>
<p>此页只用于已见案例校准，独立盲验另计。离开前请<a href="#export">复制批注</a>返回对话。</p></header>"""
            + ''.join(panels) + """<footer id="export"><h2>本页回传</h2>
<textarea readonly rows="6" aria-label="批注回传"></textarea><button disabled>复制已填批注</button><span></span>
</footer><script>
const out=document.querySelector('textarea'),btn=document.querySelector('button'),msg=document.querySelector('span');
function update(){
 const lines=[];
 for(const node of document.querySelectorAll('article')){
  const [a,b,c]=Array.from(node.querySelectorAll('select,input'),n=>n.value.trim());
  if(a||b||c)lines.push('['+node.dataset.id+'] '+(a||'交点未审')+'｜'+(b||'实量未审')+'｜'+c)
 }
 out.value=lines.length?['苏冰 Original · 批注 08 · 历史校准 · @TAG@',...lines].join('\\n'):'';
 btn.disabled=!lines.length;msg.textContent='已填 '+lines.length+' / 8'
}
document.addEventListener('input',update);update();
btn.onclick=async()=>{out.select();try{await navigator.clipboard.writeText(out.value);msg.textContent='已复制'}
catch{msg.textContent='内容已选中，请手动复制'}};</script></html>""".replace('@TAG@', TAG)).encode()


if __name__ == '__main__':
    raw = build(cards())
    PAGE.parent.mkdir(parents=True, exist_ok=True)
    if not PAGE.exists():
        publish(PAGE, raw)
    if PAGE.read_bytes() != raw:
        raise ValueError('REVIEW08_CHANGED')
    print(sha256(raw).hexdigest(), PAGE)
