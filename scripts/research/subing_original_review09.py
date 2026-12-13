"""One offline calibration page. Preserve the separate IDs for the eight earlier examples."""
from decimal import Decimal as D
from hashlib import sha256
from html import escape
import json

from scripts.research import subing_original_duration22 as clock
from scripts.research import subing_original_review08 as old
from scripts.research import subing_original_short_review as charts

trial = clock.trial
PAGE = trial.OUT / 'public/review-09.html'


def cards():
    snapshot = json.loads(trial.read(trial.REPORT, clock.SHA))
    time_evidence = json.loads(trial.read(trial.OUT / 'duration-negative.json',
        '34d81b65bd71e5fae028fb0498ab013dabc129132bf4e0a20338ef346a71dd71'))
    rank, _, blocks = trial._inputs()
    for i, item in enumerate((r for r in snapshot['records'] if r['verdict'] == 'OPEN_SHORT'), 1):
        end = clock.DT(item['end'])
        contract = item['contract']
        span = time_evidence['groups']['OPEN_SHORT'][item['end']]
        block = blocks[contract, '60m']
        segment, owned = next((s, days) for s, c, days in trial.prior._segments(rank)
                              if c == contract and trial.date.fromisoformat(item['day']) in days)
        records = {clock.DT(r[0]): r for r in block['rows'] if clock.DT(r[0]) <= end}
        frames = trial.prior._frames(block, owned, segment, trial.MARKET_SHA, end)
        rows = []
        for bar, active in frames:
            if not active:
                continue
            raw = records[bar.end]
            rows.append(dict(bar_end=raw[0], open=raw[2], high=raw[3], low=raw[4], close=raw[5], volume=raw[6],
                             ema21=bar.average, dif=bar.dif, dea=bar.dea, histogram=2*(bar.dif - bar.dea)))
        if (rows[-1]['bar_end'] != item['end'] or rows[-2]['bar_end'] != item['prior_end']
                or item['daily_at'] >= item['end'] or span['contract'] != contract or len(rows) < 2):
            raise ValueError('REVIEW09_CUTOFF')
        marker = f"L{i}  {contract}  60m  {old._stamp(end)}"
        yield marker, charts.svg_chart(rows[-48:]), (
            f"交点 {D(item['cross']):+.3f}　紧邻前高 {D(item['prior_high']):.1f}　信号时日高 {D(item['day_high']):.1f}",
            f"上一交易日日线收 {D(item['daily_close']):.1f}　EMA21 {D(item['daily_ema']):.2f}",
            f"前根 {span['previous_minutes']} 分钟，本根 {span['minutes']} 分钟。总量比 {D(span['raw_ratio']):.3f}，"
            f"每分钟量比 {D(span['per_minute_ratio']):.3f}。两根之间有休市。")


def build():
    original = trial.read(old.PAGE, '606b85af35e93b253446cd7f01a0eb191c804f105419470dadb394d2cc740c19').decode()
    prior = original[original.index('<article '):original.index('<footer')]
    panels = []
    for marker, image, notes in cards():
        lines = ''.join(f'<p>{escape(text)}</p>' for text in notes)
        panels.append(f'<article data-id="{marker}"><h2>{marker}</h2>{lines}<img src="{image}" alt="{marker}">'
                      '<label>交点 <select><option value="">未审</option><option>近零</option>'
                      '<option>偏远</option><option>不确定</option></select></label>'
                      '<label>实量 <select><option value="">未审</option><option>开空</option><option>先观察</option>'
                      '<option>放弃</option><option>不确定</option></select></label>'
                      '<input placeholder="可选说明，如时长不同时怎么判断" aria-label="补充说明"></article>')
    if len(panels) != 3 or prior.count('<article ') != 8:
        raise ValueError('REVIEW09_COUNT')
    return ("""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>苏冰 Original · 空头历史校准</title>
<style>
body{max-width:960px;margin:20px auto;padding:0 14px;color:#163044;background:#edf3f5;font:16px/1.55 system-ui}
article,header,footer,details{background:white;padding:16px;border-radius:12px;margin-bottom:14px}
details article{border-top:1px solid #cadadd;padding-inline:0}
h1,h2{font-size:20px;margin:0} p{margin:5px 0}img{width:100%;display:block}strong{color:#884315}
label{display:inline-block;margin:6px 12px 6px 0}summary,a{color:#09565a;cursor:pointer;font-weight:600}
button,select,input,textarea{font:inherit;border:1px solid #9eb6bd;border-radius:6px;padding:8px;background:white}
button{background:#105962;color:white;cursor:pointer}button:disabled{opacity:.5}input{width:min(380px,94%)}
textarea{width:95%;display:block;margin:12px 0}html{scroll-behavior:smooth}
</style><header><h1>苏冰 Original · 焦煤空头历史校准</h1>
<p>先看 3 张 60 分钟图。它们都符合本轮试算的开空条件。按当时空仓判断，选择近远与实量动作。
如果两根时长不同，备注里可以写你怎样比较量。旧图已答部分无需重复。</p>
<p>不计入独立盲验。未填保留未审。离开前请<a href="#export">复制已答内容</a>。</p></header>"""
        + ''.join(panels) + '<details><summary>批注 08 · 尚未回传的 5、30 分钟历史图（可选，8 张）</summary>'
        + '<p>5 分钟使用课例 SMA21，30 分钟使用 EMA21。原有 K1–K8 编号和图片均保留。</p>'
        + prior + """</details><footer id="export"><b id="count"></b>
<textarea aria-label="已答内容" id="out" readonly rows="6"></textarea>
<button id="copy" disabled>复制已答内容</button> <span id="message" role="status"></span></footer>
<script>
const out=document.getElementById('out'),btn=document.getElementById('copy'),msg=document.getElementById('message');
function update(){
 const lines={L:[],K:[]};
 for(const node of document.querySelectorAll('article')){
  const [a,b,c]=Array.from(node.querySelectorAll('select,input'),n=>n.value.trim());
  if(a||b||c) lines[node.dataset.id[0]].push('['+node.dataset.id+'] '+(a||'交点未审')+'｜'+(b||'实量未审')+'｜'+c);
 }
 const headers={L:'苏冰 Original · 批注 09 · 历史校准 · @NEW@',K:'苏冰 Original · 批注 08 · 历史校准 · @OLD@'};
 out.value=['K','L'].filter(k=>lines[k].length).map(k=>[headers[k],...lines[k]].join('\\n')).join('\\n\\n');
 document.getElementById('count').textContent='本次填写 '+lines.L.length+' / 3　旧图 '+lines.K.length+' / 8';
 btn.disabled=!out.value;msg.textContent='';
}
document.addEventListener('input',update);window.addEventListener('pageshow',update);update();
btn.onclick=async()=>{out.select();try{await navigator.clipboard.writeText(out.value);msg.textContent='已复制'}
catch{msg.textContent='内容已选中，请手动复制'}};
</script></html>""".replace('@NEW@',clock.SHA[:12]).replace('@OLD@',old.TAG)).encode()


if __name__ == '__main__':
    raw = build()
    PAGE.parent.mkdir(exist_ok=True)
    if not PAGE.exists():
        old.publish(PAGE, raw)
    if raw != PAGE.read_bytes():
        raise ValueError('REVIEW09_PAGE_DRIFT')
    print(sha256(raw).hexdigest(), PAGE)
