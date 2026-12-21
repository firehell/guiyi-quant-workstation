"""Rebuild the local Review 03 annotation sheet from opened calibration cases only."""

import argparse
import base64
from dataclasses import asdict, replace
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json
from pathlib import Path

from guiyi_quant.subing_original_entry_v6 import POLICY, evaluate_jm_15m_long_v6
from scripts.research import subing_original_review02_entry as prior
from scripts.research.subing_original_review02_answers import ANSWERS_SHA256, UNREVIEWED_IDS, read_answers

BASE = prior.DEFAULT_OUTPUT.parents[1]
OUTPUT = BASE / '03'
REPLAY = BASE / '02/replay'
DAILY_SHA = 'd95a1c54eec854b3058b7b3293415a3d2d48f49c338f0566de807c90c59481b4'
ENTRY_SHA = '3d763ded292c292b958236ee85ff0cd9cb574627041d582eb8141391c283c936'
NEGATIVE = {'A13a': '2025-12-12 21:15', 'A13b': '2026-01-06 09:45', 'A14': '2025-12-12 10:00'}


def checked(path, digest):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f'REVIEW03_SOURCE_DRIFT {path.name}')
    return json.loads(raw)


def save(path, data):
    if not path.exists():
        prior.sealed.publish(path, data)
    elif path.read_bytes() != data:
        raise ValueError(f'REVIEW03_EXISTING_ARTIFACT_DIFFERS {path.name}')


def february():
    replay = checked(REPLAY / 'entry-v6.json', ENTRY_SHA)['earlier_opened_calibration']
    supplement = checked(REPLAY / 'daily-check-02.json', DAILY_SHA)['cases']
    paths = (
        ('FEB10_FIFTH_01', 'subing-original-blind-v1/case-01'),
        ('FEB12_SIXTH_01', 'subing-original-batch6/blind/case-01'),
        ('A6_FEB13_SIXTH_02', 'subing-original-batch6/blind/case-02'),
    )
    charts = {}
    days = []
    for suffix, (name, path) in zip('abc', paths, strict=True):
        seal_sha = replay[name]['owner_seal_sha256']
        seal = checked(BASE.parent / f'{path}-owner-seal.json', seal_sha)
        case = checked(BASE.parent / f'{path}.json', seal['case_sha256'])
        if name in supplement:
            record = supplement[name]
            proof = record['supplement']['source']
            if (record['source_question_sha256'] != seal['case_sha256']
                    or proof['prefix_sha256'] != case['provenance']['daily_prefix_source_sha256']):
                raise ValueError('REVIEW03_DAILY_PREFIX')
            days = proof['supplemented_context']
        else:
            # Only two already disclosed prior days from the Feb 12 packet, plus Feb 13's last completed D1.
            days = days[-2:] + [case['prior_daily']]
        rows = case['context']
        if ((case['contract'], case['frequency']) != ('JM2605', '15m') or len(rows) != 28
                or rows[-1]['bar_end'] != case['cutoff'] or days[-1] != case['prior_daily']
                or len(days) != 3 or days[-1]['trading_day'] >= case['trading_day']
                or any(a['bar_end'] >= b['bar_end'] for seq in (days, rows) for a, b in zip(seq, seq[1:]))):
            raise ValueError('REVIEW03_FEBRUARY_WINDOW')
        key = 'A12' + suffix
        charts[key] = {
            'id': key, 'context': [dict(r, ema=r['ema21']) for r in rows],
            'daily_context': [dict(r, ema=r['ema21']) for r in days],
            'owner_seal_sha256': seal_sha, 'question_sha256': seal['case_sha256'],
            'original_answer': seal['owner_response'],
            **{k: case[k] for k in ('cutoff', 'volume_ratio', 'cross_height', 'cross_fraction')},
        }
    return charts


def build():
    owner = read_answers()
    rows, rank, source = prior.archive.load_source()
    charts = february()
    for key, at in NEGATIVE.items():
        fact = prior.window_fact(key, at, rows, rank, source)
        options = prior.entry_options(fact['context'], fact['daily_context'], source)
        fact['forecast'] = {name: asdict(evaluate_jm_15m_long_v6(**options, **flags))
                            for name, flags in (('strict', {}), ('research', prior.RESEARCH))}
        if any(v['intent'] or v['evidence']['near_zero'] != 'UNCONFIRMED' for v in fact['forecast'].values()):
            raise ValueError('REVIEW03_NEGATIVE_FORECAST_DRIFT')
        charts[key] = fact
    heights = [round(charts[k]['cross_height'], 3) for k in NEGATIVE]
    if heights != [-8.188, -9.567, -11.994]:
        raise ValueError('REVIEW03_CROSS_DRIFT')
    a9 = json.loads((BASE / '02/a/question-lock.json').read_bytes())['facts']['A9']
    opts = prior.entry_options(a9['context'], a9['daily_context'], source)
    market = opts.pop('observation')
    reduced = (market.previous_volume * Decimal('.97')).to_integral_value(rounding=ROUND_HALF_UP)
    if (market.previous_volume, market.volume, reduced) != (88556, 89471, 85899):
        raise ValueError('REVIEW03_VOLUME_DRIFT')
    # No real-market action can be carried out from a what-if input.
    scenario = replace(market, volume=reduced)
    forecasts = {}
    for fallback in (False, True):
        options = prior.RESEARCH | {'use_lower_volume_observe_assumption': fallback,
                                    'use_a9_volume_ladder_assumption': True}
        answer = evaluate_jm_15m_long_v6(scenario, **opts, **options)
        if answer.intent is not None or answer.evidence.volume_ladder_basis is not None:
            raise ValueError('REVIEW03_VOLUME_NOT_UNCLASSIFIED')
        forecasts['with_conservative_fallback' if fallback else 'without_fallback'] = {
            'status': answer.status, 'conditional_action': answer.conditional_action, 'reasons': answer.reasons}
    return {
        'mode': 'OPENED_CALIBRATION_ONLY', 'original_blind_scoring': False,
        'previous_answers_sha256': ANSWERS_SHA256, 'carried_over': owner['unreviewed'],
        'entry_policy': POLICY, 'archive': {**source, 'rank1_mapping': prior.archive.MAPPING_SHA},
        'entry_replay_sha256': ENTRY_SHA, 'daily_replay_sha256': DAILY_SHA, 'charts': charts,
        'A15': {'scenario': 'COUNTERFACTUAL_ONLY', 'cutoff': a9['cutoff'], 'actual': market.volume,
                'previous': market.previous_volume, 'hypothetical': reduced, 'forecast': forecasts},
    }


def lock():
    raw = (json.dumps(build(), ensure_ascii=False, indent=2, allow_nan=False, default=str) + '\n').encode()
    OUTPUT.mkdir(exist_ok=True)
    save(OUTPUT / 'question-lock.json', raw)
    print('Review 03', sha256(raw).hexdigest())


LOCK_SHA = '81cfe31ba6290d127c6462b52de3ca15ee33b916a2e35c8f770173ab96c8cf2c'


def render():
    from tempfile import TemporaryDirectory

    data = checked(OUTPUT / 'question-lock.json', LOCK_SHA)
    with TemporaryDirectory() as temp:
        for key, case in data['charts'].items():
            image = Path(temp) / f'{key}.png'
            prior.render_question(case, image)
            save(OUTPUT / image.name, image.read_bytes())


def questions():
    owner = read_answers()
    carried = json.loads((BASE / '02/c-final/items.json').read_bytes())
    if tuple(i['id'] for i in carried) != UNREVIEWED_IDS:
        raise ValueError('REVIEW03_UNREVIEWED_SET')
    for item in carried:
        if owner['answers'][item['id']]['status'] != 'UNREVIEWED':
            raise ValueError('REVIEW03_ANSWER_ALREADY_RECORDED')
        item['images'] = ['02/c-final/' + name for name in item['images']]
    carried[0]['kind'] = '真实图例 · 大周期支持空头及等量为假设'
    opening = [
        dict(id='A12', title='2 月 10 日为什么等量仍开多？', kind='旧例复看 · 只补判断依据',
             scenario='三图均为近零金叉，日线 EMA21 下行。2 月 10 日 10:00 收在 15 分钟均线下方 2.19 点，'
                      '均线仍向下。你当时实量 11,021 手先观察，等量 22,080 手开多。补齐日线后模型对等量仍待确认。',
             draft='2 月 10 日我保留原判。最近几根低点连续抬高，价格在靠近均线，这次等量我愿意提前开多。'
                   '2 月 12 日已经站稳，等量开多。2 月 13 日只是刚贴回，等量仍等。这里只解释这组图，不固定根数。',
             images=['03/A12a.png', '03/A12b.png', '03/A12c.png'],
             source='图 1、2、3 依次是 2 月 10、12、13 日。低点抬高是待审解释。如依据不同，请直接改写。'),
        dict(id='A13', title='两个交点落在已判近、远之间', kind='真实图例 · 分别看两个交点',
             scenario='此前 −7.902 判近，−11.178 判远。新图 1 是 12 月 12 日 21:15 的 −8.188，图 2 是 1 月 6 日 09:45 的 −9.567。'
                      '模型对两图都保留待确认。',
             draft='图 1 的 −8.188 算近零，图 2 的 −9.567 偏远。只标这两张图，不推导固定阈值。',
             images=['03/A13a.png', '03/A13b.png'], source='只判断金叉交点。成交量与是否开仓留在本题之外。'),
        dict(id='A14', title='负侧更远的交点能否直接排除？', kind='真实图例 · 区分本例与通用规则',
             scenario='图 1 是 12 月 12 日 10:00 的 −11.994。图 2、3 是已判远的 −11.178 和 −16.597。'
                      '模型目前需要人工标注才能判远。若可推到同合约其他图，请写明适用条件。',
             draft='−11.994 也偏远。这三例都保留为远例。对其他焦煤 15 分钟金叉仍逐图判断，不自动把 −11.178 当作分界线。',
             images=['03/A14.png', '02/a/a7b.png', '../subing-original-batch6/entry/entry-a1.png'],
             source='前两张与 A1 均为 JM2605 已开放校准图，只比较负侧，不镜像到正侧。'),
        dict(id='A15', title='前根量的 97% 还开多吗？', kind='A9 原图 · 仅改变本根量',
             scenario='1 月 30 日 21:30 交点 +1.331。前量 88,556 手，你认可 87,670 手（约 99%）开多、84,128 手（约 95%）观察。'
                      '只把本根改成 85,899 手（约 97%），其他条件不变。',
             draft='这张图在 85,899 手时我先观察。只补这一档，不把 97% 设为各场景通用门槛。',
             images=['02/a/a9.png'], source='图上仍显示实量 89,471 手。97% 是假设量，模型尚无已确认的判断。'),
    ]
    return [('C · 空头交点', '先核对三个品种与周期组合，C3 另看量能', carried[:3]),
            ('P · 仓位与排序', '假设情境，按你实际会采取的动作改写', carried[3:]),
            ('A · 焦煤开仓', 'JM2605  15 分钟金叉，草案只供校准', opening)]


def js(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c')


def page():
    checked(OUTPUT / 'question-lock.json', LOCK_SHA)
    if prior.archive.digest(BASE.parent / 'subing-original-batch6/entry/entry-a1.png') != (
            '48e0b83a286d9593c34d0d279d0a9be53ce99e1880e2cf32a65f7cda3cafb6c7'):
        raise ValueError('REVIEW03_A1_IMAGE_DRIFT')
    groups, images, hashes = [], {}, {}
    for title, scope, items in questions():
        group = []
        for item in items:
            pictures = []
            for index, name in enumerate(item['images'], 1):
                raw = (BASE / name).read_bytes()
                if not raw.startswith(b'\x89PNG\r\n\x1a\n'):
                    raise ValueError('REVIEW03_IMAGE_FORMAT')
                label = f"{item['id']} 图{index}"
                pictures.append(label)
                images[label] = 'data:image/png;base64,' + base64.b64encode(raw).decode()
                hashes[name] = sha256(raw).hexdigest()
            group.append([item['id'], item['title'], item['scenario'], item['draft'], pictures,
                          item['kind'], item['source']])
        groups.append([title, scope, group])
    payload = 'const groups=' + js(groups) + ', images=' + js(images) + ';'
    ref = sha256(payload.encode()).hexdigest()[:12]
    # The prior template and source images have already passed the Review 02 receipt checks.
    template = (BASE / 'review-02.html').read_text()
    head, rest = template.split('<main>', 1)
    _, rest = rest.split('<div id="list">', 1)
    body, script = rest.split('const groups=', 1)
    _, script = script.split('const byId=', 1)
    header = f"""<main><div id="info">苏冰 ORIGINAL　/　人工校准 03　·　10 项　·　{len(images)} 张图</div>
<h1>空头、仓位与焦煤开仓复核</h1>
<p class="tip">先改有分歧的项，拿不准就标「待定」。看完一组后可点「认可本组其余草案」。</p>
<small>批注 02 留下 6 项，本轮补 4 项。全部从未审开始。点图放大，左右方向键切换同题图片。完成后复制回复发回对话。</small>
<nav id="jump" aria-label="快速跳转"></nav>
<details><summary>已确认的原则 <span>只作对照</span></summary><div id="ref">
<p>按品种、周期与方向分别看交点。空头对照前高，量能与交点范围独立核对。</p>
<p>先按风险预算和止损距离定仓，普通首减约四分之一。多个机会先看大周期方向，再比较交点、量能与风险占用。</p>
<p>本轮是看过草案后的校准。未审及待定不会被采纳，原答复与答前记录单独保留。</p>
</div></details><div id="list">"""
    script = script.replace('批注 02', '批注 03').replace('32d6b6f8268c', ref).replace('-02.txt', '-03.txt')
    extra = """
.thumb:only-child{width:100%}.thumb span{pointer-events:none}
#A12 .thumb,#A14 .thumb{width:32%}
.row p{line-height:1.7}.row textarea{line-height:1.7}
.state{min-width:3em}.groupbody .intro b{font-size:14px;color:#48605e}
.compare{width:100%;border-collapse:collapse;font-size:13px;text-align:center;margin:10px 0}
.compare th,.compare td{border-bottom:1px solid #dae6e2;padding:5px 2px}
.compare th{background:#eef6f3;color:#185549;font-weight:600}
.compare td:first-child{font-weight:600}
@media(max-width:720px){#A12 .thumb,#A14 .thumb{width:48%}}
</style>"""
    head = head.replace('批注 02', '批注 03').replace('</style>', extra)
    script = script.replace("  if(charts.length){", """
  const comparisons={
    A12:[['日期','收盘 − 15m EMA21','原判 · 等量'],['2 月 10 日','−2.19','开多'],['2 月 12 日','+5.06','开多'],['2 月 13 日','+0.34','观察']],
    P3:[['原手数',1,2,3,5,6,8],['草案减仓',0,0,0,1,1,2],['剩余',1,2,3,4,5,6]],
    P4:[['机会','距零轴','量比','资金','风险'],['甲','0.08%','1.25','7 万','4,000'],['乙','0.16%','2.00','5 万','2,000']],
    P5:[['可用 6.5 万','原需资金','资金差额'],['甲','7 万','缺 0.5 万'],['乙','5 万','余 1.5 万']]
  };
  if(comparisons[id]){
   const table=el('table',null,'compare');
   comparisons[id].forEach((values,i)=>{const tr=el('tr');for(const v of values)tr.append(el(i?'td':'th',v));table.append(tr)});
   left.append(table);
  }
  if(charts.length){""")
    script = script.replace('  right.append(box,bar);', """  right.append(el('small','待审草案 · 可直接改写'));
  right.append(box,bar);""")
    script = script.replace("  right.append(box,bar);row.append", """  right.append(box,bar);
  if(id==='A12'){
   const keep=button('只保留原判，原因待定',()=>{
    box.value='2 月 10 日实量观察、等量开多的原判断保留。具体依据待定，暂不归因于低点抬高。';
    r.status='edited';resize(box);changed()
   });
   r.keep=keep;right.append(keep)
  }
  row.append""")
    script = script.replace('r.agree.disabled=', 'if(r.keep)r.keep.disabled=r.box.value!==r.draft||r.status==="hold";r.agree.disabled=')
    key = "const key='subing-owner-20261212-remarks-03-" + ref + "';"
    html = head + header + body + payload + '\n' + key + '\nconst byId=' + script
    save(OUTPUT / 'items.json', prior.sealed.encoded({
        'page_id': ref, 'original_blind_scoring': False, 'question_sha256': LOCK_SHA,
        'groups': groups, 'image_sha256': hashes, 'html_sha256': sha256(html.encode()).hexdigest(),
    }))
    save(BASE / 'review-03.html', html.encode())
    print(ref, len(images), BASE / 'review-03.html')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('lock', 'render', 'page'))
    args = parser.parse_args()
    {'lock': lock, 'render': render, 'page': page}[args.action]()
