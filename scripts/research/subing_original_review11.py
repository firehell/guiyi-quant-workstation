"""Optional calibration on previously reviewed history. No blind inputs or scoring."""
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
from html import escape
from pathlib import Path

from scripts.research import subing_original_close24 as close
from scripts.research import subing_original_short_review as charts
from scripts.research.subing_original_batch6 import publish


PAGE = Path(__file__).resolve().parents[2] / 'output/subing-original-evidence-24/public/review-11.html'


def _shorts(report):
    _, _, _, factors, hashes = close.old.old._archive()
    if report['market_sha256'] != hashes:
        raise ValueError('REVIEW11_SOURCE')
    output = {}
    for episode in report['episodes']:
        freq = episode['scope']
        if episode['day'] != '2026-01-21' or freq == '15m':
            continue
        root = episode['unconfirmed'][0]
        at = datetime.fromisoformat(root['at'])
        visible = [dict(row, ema21=row['ema'], histogram=2*(D(str(row['dif'])) - D(str(row['dea']))))
                   for end, row in factors[freq].items() if end <= at][-36:]
        if (len(visible) != 36 or datetime.fromisoformat(visible[-1]['bar_end']) != at
                or D(visible[-2]['high']) != D(root['previous_high']) or D(visible[-1]['close']) != D(root['close'])
                or D(str(visible[-1]['ema'])) != D(root['ema21'])):
            raise ValueError('REVIEW11_CHART')
        label = charts.time_text(visible[-1])
        caption = (f"{label}　收 {D(root['close']):.1f}，前高 {D(root['previous_high']):.1f}，"
                   f"EMA21 {D(root['ema21']):.2f}。")
        output[freq] = (caption, charts.svg_chart(visible))
    return output


def build():
    report = close.replay()
    shorts = _shorts(report)
    tail = [r for r in report['rows'] if r['day'] == '2026-01-22' and r['scope'] == '60m']
    if ([D(r['gross']) for r in tail] != [0, 0, -240] or [D(r['round_net']) for r in tail[:2]] != [D('-27.048')]*2):
        raise ValueError('REVIEW11_CLOSE')
    cards = []

    def add(code, title, detail, choices=(), image=''):
        options = ''.join(f'<option>{escape(v)}</option>' for v in choices)
        select = (f'<select aria-label="{code} 选择"><option value="">未审</option>{options}</select>'
                  if options else '')
        plot = f'<img alt="JM2605 {code} 完成线" src="{image}">' if image else ''
        cards.append(f'<article data-id="{code}"><h2><span>{code}</span> {title}</h2><p>{detail}</p>{plot}{select}'
                     f'<textarea aria-label="{code} 备注" placeholder="可直接写你的判断，留空跳过" rows="2"></textarea></article>')

    info, image = shorts['60m']
    add('S3', '60 分钟空单，连续第二次收破前高',
        info + '首破已减 1 手，余 3 手。中间没有回落，这次怎么处理？',
        ('再减 2 手留 1 手', '再减 1 手留 2 手', '清仓', '继续拿 3 手'), image)
    info, image = shorts['30m']
    add('S4', '30 分钟空单，第三次收破前高',
        info + '这里另算一笔。此前 4 手减到 3 手，回落后再破减到 1 手。现在仍在均线下，最后 1 手怎么处理？',
        ('清仓', '继续持有，等独立全平条件'), image)
    add('P8', '尾盘怎么判亏损仓',
        '1 月 22 日，60 分钟空仓 4 手。14:50 与 14:55 浮动毛损益都是零，计入开仓费后亏 27.048 元。14:58 浮亏 240 元。'
        '你几点开始检查，按余仓浮亏还是整笔扣费后算？这例何时提出全平，日线仓是否也适用？')
    add('P9', '开仓周期的 EMA21 加减 15 点',
        '保护价已确定。如果盘中价格触及保护价，收盘却已收回，你在哪个时点认定保护触发？',
        ('盘中触价就触发', '等 1 分钟收盘确认', '等开仓周期收盘确认', '等当前管理周期收盘确认'))
    add('T5', '空单升到上一级管理',
        '如果连续六根守住各自前高、没有减平仓，且有浮盈，上级最近完成线也支持空头，第六根恰好落在上级线中间，什么时候正式交接？',
        ('第六根后交接，只看之后首根完整上级线', '留在原周期，等共同收盘时再核对', '不自动交接'))
    add('A19', '两次缩量的原判是否保留',
        'A4 休息后第一根守在上行均线上，假设九成量时你等。J3 同一时段下探均线后收回，实量 89.19% 时你开多。'
        '两组前后 K 线都是完整 15 分钟。若仍保留两次判断，哪个差异最关键？若改判请写编号。')
    add('A20', '部分周期同向与反向交叉',
        '只有部分周期同时或先后合格，按哪档管？已有仓是否加仓？什么周期出现反向交叉才减 1 手？最后 1 手如何处理？')
    add('P10', '早盘不追高的适用范围',
        '课程提及前 15 分钟偏离均价至少 1% 且均价上冲无力时不追。你怎样认定无力、从何时开始算均价？夜盘和休息后复开是否重算，何时可以再开？')
    body = ''.join(cards)
    key = sha256(body.encode()).hexdigest()[:12]
    return ("""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>苏冰 Original · 批注 11</title>
<style>
*{box-sizing:border-box}body{margin:20px auto 64px;padding:0 12px;max-width:944px;background:#eef3f4;color:#173344;font:16px/1.55 system-ui}
article,header,footer{border:1px solid #cddcde;border-radius:14px;background:white;padding:clamp(12px,3vw,24px);margin-bottom:15px}
h1,h2,p{margin:0 0 10px}h1{font-size:24px}h2{font-size:18px}span{color:#106c66}img{width:100%;display:block;margin:10px auto}
textarea,button,select{display:block;padding:10px;border:1px solid #9cb7be;border-radius:8px;font:inherit;margin-top:10px;max-width:100%}
textarea{width:100%;resize:vertical}button{background:#075d58;color:white}button:disabled{opacity:.5}a{color:#075d58}
</style><header><h1>焦煤 JM2605 · 批注 11</h1>
<p>历史规则校准，给定仓位，不计盲验。两张图各自独立，读到黄色末根为止。选项没有默认答案。可直接写备注，只复制已答项。</p>
<a href="#export">跳到汇总</a>　请在关闭前复制，页面不会上传或保存答案。</header>"""
            + body + '<footer id="export"><b id="count"></b><textarea rows="6" readonly aria-label="已答汇总"></textarea>'
            '<button disabled>复制已答内容</button><p role="status"></p></footer><script>const key="' + key + '";' + """
const box=document.querySelector('footer textarea'),button=document.querySelector('button'),msg=document.querySelector('[role=status]');
function sync(){
 const lines=[];
 for(const card of document.querySelectorAll('article')){
  const ans=[card.querySelector('select')?.value,card.querySelector('textarea').value.trim()].filter(Boolean);
  if(ans.length)lines.push('['+card.dataset.id+'] '+ans.join('，'));
 }
 button.disabled=!lines.length;msg.textContent='';
 document.getElementById('count').textContent='已答 '+lines.length+' / 8';
 box.value=lines.length?['苏冰 Original · 批注 11 · 历史校准 · '+key,...lines].join('\\n'):'';
}
document.addEventListener('input',sync);window.addEventListener('pageshow',sync);sync();
button.onclick=async()=>{try{await navigator.clipboard.writeText(box.value);msg.textContent='已复制，请粘贴到对话。'}
catch{box.focus();box.select();msg.textContent='请手动复制已选内容。'}};
</script></html>""").encode()


if __name__ == '__main__':
    data = build()
    PAGE.parent.mkdir(exist_ok=True, parents=True)
    if not PAGE.exists():
        publish(PAGE, data)
    if PAGE.read_bytes() != data:
        raise ValueError('REVIEW11_DRIFT')
    print(PAGE, sha256(data).hexdigest())
