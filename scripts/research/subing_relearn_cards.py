"""Local text provenance and scope, never used to make trading decisions."""
from collections import Counter
from hashlib import sha256
from html import unescape
import json
import re

from scripts.research.subing_course_cards import ACTION, PROXY, RULES
from scripts.research.subing_dynamic_cards import cards as earlier

APPENDIX = '分享或期权附录'


def groups():
    changes = {}
    for keys, text in (
        ('00103 00203 00302 01002 01206 01603 01904',
         '先突破、回踩同周期均线并守住起点，再放量增仓破日极值。窗口与量仓要求是研究定义'),
        ('01104 01405 01802', '在先日线逆向时不加仓、不换更大周期，尾盘发清仓义务。方向层级、对称性和时点为代理'),
        ('00701 01601 02006', 'active 使用过去五日的日榜次数，受 20 品种范围、1% 及至少两次的研究门槛约束'),
        ('00506 01106 01906', '放量突破试一手另做对照。补充组在核实分时方向后，另测具有多项支持的一手例外，轻仓不加'),
        ('01202 02005', '主比较先查四项，补充组加入分时均价并检验五项取三。交叉时点与量能尺度是代理'),
        ('00303', '在先上级及 15 分钟信号前的 5 分钟 SMA21 分开对照。未独立交易 5 分钟'),
        ('00304 00403', '开仓平台回箱连续三根先减，重新进入后穿过反侧退出。另测第八根无毛浮盈退出'),
        ('00703', '日线收破上一根极值且动能转弱时暂停同向新开，未量化大幅偏离'),
        ('00805', '开盘脱离均价 1% 为本人确认。补充组核实日内累计均价，暂缓追价与稳定后轻仓的数值条件为代理'),
        ('00806', '对照历史交点中位数与双线绝对值除以价格，0.5% 为假设'),
        ('00903', '按本级方向、交叉和前高管理，另测放量一手试单。逢高距离未定义'),
        ('00904', '以新增实际成交测毛亏，未减仓时发减回底仓数量的义务，FIFO 不指定优先平哪笔'),
        ('01201', '同刻反向不做，同向取最大合格级别。不以结构打分覆盖 A26'),
        ('01803', '单列主管 3、5、8 根延续观察。tempo 只在初始周期第八根无毛浮盈时试验退出'),
    ):
        for code in keys.split():
            changes[f'c{code[:3]}_r{code[3:]}'] = (PROXY, text)
    changes['c002_r01'] = ACTION, '收盘、均线斜率、实际候选分钟开盘与滑点后报价逐项核对方向'
    changes['c017_r05'] = ACTION, '当日新开空单，以信号时已形成的日高为准，主管收盘严格越过时全清'
    return changes


def cards():
    base = earlier()
    changes = groups()
    if not changes.keys() <= {r['id'] for r in base}:
        raise ValueError('RELEARN_CARDS')
    result = []
    for row in base:
        key = row['id']
        status, text = changes.get(key, (row['status'], row['detail']))
        if int(key[1:4]) >= 21:
            status, text = APPENDIX, '单列留存，不以分享者经验、期权组合或转述语句定义苏冰期货规则'
        result.append(dict(id=key, title=row['title'], status=status, detail=text, previous=row['status']))
    return result


def notes(deck):
    """Verify historical comparisons against the actual note bodies. Keep unlocated claims separate."""
    ids = {r['id'] for r in deck}
    data = RULES.parent
    pages = {p['id']: p['text'] for p in json.loads((data / 'integration/notion-current.json').read_bytes())}
    rows = json.loads((data / 'closure/notion-reconciliation-complete.json').read_bytes())
    sources = {}
    for row in rows:
        page_id = row['note_page_id']
        text = pages[page_id]
        pin = sources[page_id] = sha256(text.encode()).hexdigest()
        quote = row['note_quote']
        if (not quote or not (quote in text or quote in unescape(re.sub('<[^>]+>', '', text)))
                or not set(row['rule_ids']) <= ids or row.get('note_snapshot_sha256', pin) != pin):
            raise ValueError('NOTE_SOURCE')
    if len(sources) != 15 or len(set(r['id'] for r in rows)) != len(rows) or len(rows) != 85:
        raise ValueError('NOTES')
    return dict(pages=len(sources), checks=len(rows), relations=dict(Counter(r['relation'] for r in rows)))
