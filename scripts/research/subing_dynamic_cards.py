"""Changes to teaching examples relative to the preceding study. Report only."""
from scripts.research.subing_course_cards import ACTION, MISSING, PROXY, cards as reviewed


# ACTION credits the stated sub-action, never agreement with the author's
# complete rule. The first six stages and shared portfolio are separate runs.
CHANGES = {
    'c001_r03': (MISSING, '追加须再破前根，未要求先有回调再突破原位'),
    'c001_r04': (PROXY, '单品种先试仓，同日最多等量追加一次，未还原递减金字塔'),
    'c002_r03': (MISSING, '未分别确认回调和第二次突破，顺势突破前根不足以证明二次确认'),
    'c002_r05': (ACTION, '对已确认平台分别跟踪突破后的第一至第三根是否收回区间'),
    'c003_r01': (PROXY, '单品种按日初权益的 0.5% 估算保护风险，比例为假设，跳空可能超预算'),
    'c003_r02': (PROXY, '加仓前核验突破、浮盈及实际候选分钟开盘价，未重建全部位置判断'),
    'c003_r04': (PROXY, '入场时已识别同向平台突破才保留边界，收回时清仓，未另判无延续'),
    'c004_r02': (PROXY, '增加平台返回与背离保护，冲突取优先退出原因，盘中裁量未核实'),
    'c004_r03': (PROXY, '已留存的开仓平台边界在主管收盘时再次核查，平台算法为假设'),
    'c004_r04': (PROXY, '分段账户按预计损失反算容量，再受最小量、四倍上限与保证金约束'),
    'c005_r02': (PROXY, '分段账户仅在浮盈并再突破后追加，未用全部浮盈换算手数'),
    'c005_r05': (ACTION, '浮盈后逐级复查上级是否支持，新增 60 分钟交接至日线'),
    'c005_r06': (PROXY, '轻试后拒绝浮亏追加，尚未复现回调支撑判断'),
    'c007_r01': (PROXY, '盘前以五日方向效率排名及板块多数筛选关注范围，未复现盘中热点裁量'),
    'c007_r06': (PROXY, '同向高低点配合背离标记趋势后期，限制新开，不单凭阶段平仓'),
    'c008_r02': (ACTION, '记录突破后三根仍在原区间外的事实，不作为所有交易必等三根的要求'),
    'c008_r04': (PROXY, '不移动原初始保护，另以浮盈和已确认高低点收紧保护，非固定保留利润比例'),
    'c009_r01': (PROXY, '分段账户受预计损失预算限制，不允许亏损摊平'),
    'c009_r04': (MISSING, '原生回执可分辨追加腿，仍按先进先出，不能称新增仓优先退出'),
    'c010_r02': (MISSING, '同日加仓只检查前根突破，未区分合格回调后再突破'),
    'c011_r02': (ACTION, '不利背离确认后检查退出，背离本身不产生反向开仓'),
    'c012_r01': (PROXY, '同刻同向按结构、放量突破和周期排序，未逐图还原人工选图'),
    'c012_r05': (ACTION, '底背离用于空头保护、顶背离用于多头保护，均不直接开反向仓'),
    'c012_r06': (PROXY, '分段账户只在首次入场当日、顺向突破前根时允许一次追加'),
    'c014_r01': (PROXY, '除均线外，保留已识别的入场平台边界，未逐根复查所有入场条件'),
    'c014_r02': (PROXY, '突破后跟踪三根，只用作一种可复算的观察长度，灵活时长仍未知'),
    'c015_r01': (MISSING, '允许接到日线管理，日线独立入场与低点退出后再入均未验证'),
    'c015_r02': (ACTION, '单品种分段账户先试仓，符合条件才追加，组合另按单次开仓验证'),
    'c016_r03': (MISSING, '追加未同时复核回调、压力、量能、持仓量和均线支撑'),
    'c017_r03': (ACTION, '逐级接管扩至日线，实际盈利、完整根数、上级方向和时点分别核查'),
    'c019_r04': (PROXY, '同日一次计划追加与补亏分开，工程窗口和数量未由讲师确认'),
    'c020_r04': (PROXY, '按止损距离和当日成本推算组内总手数，受预算与最小下单量限制'),
    'c020_r06': (PROXY, '盘前关注使用五日涨跌与走势效率排名，板块剔除自身，窗口和人数为假设'),
    'c021_r02': (PROXY, '有入场平台的仓位收回边界按主管收盘退出，未复现主观区间画法'),
    'c022_r03': (PROXY, '单品种验证追加，组合验证共享风险，两者尚未在同一账户联动'),
}


def cards():
    rows = reviewed()
    if not CHANGES.keys() <= {row['id'] for row in rows}:
        raise ValueError('CARD_MAPPING')
    result = []
    for row in rows:
        key = row['id']
        status, detail = CHANGES.get(key, (row['status'], row['detail']))
        if key in CHANGES:
            detail = f'第{int(key[1:4])}课 · {detail}'
        result.append(dict(row, status=status, detail=detail, previous=row['status'], changed=key in CHANGES))
    return result
