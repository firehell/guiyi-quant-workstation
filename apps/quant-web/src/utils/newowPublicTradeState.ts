/** Public v3.5.11 strategy-detail, resolveTradeState / renderStrategyStateCard.
 * The caller supplies exchange-session phases and page-reference facts as of one snapshot. */
export type PublicSessionPhase = 'pre' | 'open' | 'near_close' | 'break' | 'post' | 'closed' | 'unknown'
export interface NewowPublicTradeFacts {
  tradingDay?: string | null
  chartDay?: string
  missingMinuteEnds?: string[]
  kind: 'trend' | 'osc'
  period: string
  clock: {
    phase: PublicSessionPhase
    asOf?: string
    tradingDay?: string | null
    minutesToOpen?: number | null
    minutesToConfirm?: number | null
  } | null
  ready: boolean
  dailySignal: 'buy' | 'hold' | 'sell' | 'clear' | 'wait' | null
  buyToday: boolean | null
  week?: { key: string; closed: boolean; distance?: string; triggered: boolean; at?: string | null; signal: string | null } | null
  /** undefined means projection unavailable, null means a verified empty reference list. */
  latestTrade: { holding: boolean; buyPrice: number | null; markChangePct?: string | null; buyBarIsLive?: boolean } | null | undefined
  price?: number | null
  trendLine?: number | null
  volumeConfirmed?: boolean | null
  volumeRatio?: number | null
  oscLine?: number | null
  target?: number | null
  targetType?: string | null
  weeklyTarget?: number | null
  weeklyCost?: number | null
  oscDay?: 'holding' | 'flat' | null
  oscWeek?: 'holding' | 'flat' | null
}

type TrendId = 'S0a' | 'S0b' | 'PRE' | 'CLOSED' | 'BREAK' | 'S1' | 'S2' | 'S3' | 'S4' | 'S5' | 'S6' | 'S7_HOLD' | 'S7_WAIT'
type OscId = 'OSC_UNKNOWN' | 'OSC_REFERENCE_UNKNOWN' | 'OSC_PRE' | 'OSC_CLOSED' | 'OSC_BREAK' | 'OSC_OPEN_HOLD' | 'OSC_OPEN_FLAT' | 'OSC_POST_HOLD' | 'OSC_POST_FLAT'
type CardTone = 'neutral' | 'warning' | 'info' | 'holding'
type PriceRow = { label: string; value: number | null; note: string }
interface TradeStateCard {
  id: TrendId | OscId | 'W0' | 'W1' | 'W2' | 'W3' | 'W4'
  badge: string
  tone: CardTone
  line: string
  detail: string
  prices: PriceRow[]
  action?: string
  floatingReturn?: number
  scope?: string
  scopeHint?: string
  volumeHint?: string
  volume?: { label: string; weak: boolean }
  cycle?: string
}

function positive(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0
}

export function newowPublicTrendState(f: NewowPublicTradeFacts): TrendId {
  const phase = f.clock?.phase ?? 'unknown'
  if (!f.ready) return 'S0a'
  if (f.dailySignal == null || f.buyToday == null || phase === 'unknown') return 'S0b'
  if (phase === 'closed') return 'CLOSED'
  if (phase === 'break') return 'BREAK'
  if (phase === 'pre') return 'PRE'
  const hold = f.dailySignal === 'buy' || f.dailySignal === 'hold'
  if (phase === 'post') return hold ? 'S7_HOLD' : 'S7_WAIT'
  if (!f.buyToday) return hold ? 'S1' : 'S2'
  if (phase === 'near_close') return hold ? 'S6' : 'S5'
  return hold ? 'S3' : 'S4'
}

/** Uses only the oscillation strategy's day/week snapshots and current chart reference position. */
export function newowOscCycleCopy(f: NewowPublicTradeFacts): string {
  if (f.kind !== 'osc' || !f.clock || f.clock.phase === 'unknown' || !f.oscDay || !f.oscWeek || f.latestTrade === undefined) return ''
  const held = f.latestTrade?.holding === true
  const target = positive(f.weeklyTarget) ? f.weeklyTarget.toFixed(2) : ''
  const cost = positive(f.weeklyCost) ? f.weeklyCost.toFixed(2) : ''
  if (f.oscDay === 'holding' && f.oscWeek === 'holding') {
    return '日线周线同向持仓' + (target ? '，目标看周线 ' + target : '')
  }
  if (f.oscDay === 'holding') {
    if (held) return '日线持仓、周线未建仓：中线支撑尚未确认'
    return '日线已建仓、周线未建仓' + (cost ? '：回落至周线吸筹 ' + cost + ' 才有更大机会' : '')
  }
  if (f.oscWeek === 'holding') {
    if (held) return '日线已清仓、周线未清仓' + (target ? '：可继续持有至周线目标 ' + target : '')
    return '日线已清仓、周线未清仓：周线上涨未到位，可高抛低吸' + (target ? '做到周线目标 ' + target : '')
  }
  return '日线周线均未建仓' + (cost ? '：等周线吸筹 ' + cost : '')
}

function card(id: TradeStateCard['id'], badge: string, line: string, detail: string, tone: CardTone = 'neutral'): TradeStateCard {
  return { id, badge, line, detail, tone, prices: [] }
}

function addPrice(c: TradeStateCard, label: string, value: number | null | undefined, note: string) {
  c.prices.push({ label, value: positive(value) ? value : null, note })
}

function addEntry(c: TradeStateCard, f: NewowPublicTradeFacts, note: string, pending = false) {
  const entry = pending ? null : f.latestTrade?.buyPrice
  addPrice(c, '建仓价', entry, note)
  if (f.latestTrade && 'markChangePct' in f.latestTrade) {
    if (positive(entry) && f.latestTrade.markChangePct != null) c.floatingReturn = Number(f.latestTrade.markChangePct)
  } else if (positive(entry) && positive(f.price)) c.floatingReturn = (f.price - entry) / entry * 100
}

function countdown(minutes: number | null | undefined) {
  if (!positive(minutes)) return ''
  const m = Math.floor(minutes)
  return m >= 60 ? Math.floor(m / 60) + ' 小时 ' + (m % 60) + ' 分' : m + ' 分'
}

function positionText(held: boolean | undefined) {
  return held === undefined ? '参考仓位待确认' : held ? '持仓中' : '空仓'
}

function phaseCard(f: NewowPublicTradeFacts, id: 'PRE' | 'CLOSED' | 'BREAK' | 'OSC_PRE' | 'OSC_CLOSED' | 'OSC_BREAK', held: boolean | undefined) {
  if (f.clock?.phase === 'pre') {
    const remaining = countdown(f.clock.minutesToOpen)
    return card(id, '盘前 · 待开盘', positionText(held) + ' · ' + (remaining ? '距开盘约 ' + remaining : '尚未开盘'), '开盘后开始判定建仓条件。')
  }
  if (f.clock?.phase === 'break') {
    return card(id, '休息时段', positionText(held) + ' · 等待下一时段开盘', '休息期间暂停盘中判定，下一交易时段恢复。')
  }
  return card(id, '休市', held === undefined ? positionText(held) : held ? '持仓中，下一交易日开盘恢复判定' : '已清仓，等待下一次建仓', '休市期间以最近交易日定稿与历史参考记录为准。')
}

function oscCard(f: NewowPublicTradeFacts): TradeStateCard {
  const phase = f.clock?.phase ?? 'unknown'
  if (phase === 'unknown') return card('OSC_UNKNOWN', '待计算', '交易时段待确认', '等待交易日及交易时段事实。')
  if (f.latestTrade === undefined) return card('OSC_REFERENCE_UNKNOWN', '待计算', '参考仓位待确认', '等待当前周期、当前合约的参考交易记录。')
  const held = f.latestTrade?.holding === true
  let c: TradeStateCard
  if (phase === 'pre' || phase === 'closed' || phase === 'break') {
    c = phaseCard(f, phase === 'pre' ? 'OSC_PRE' : phase === 'closed' ? 'OSC_CLOSED' : 'OSC_BREAK', held)
  } else if (phase === 'post' && f.period === '1w') {
    c = held
      ? card('OSC_POST_HOLD', '周线参考持仓', '最近已完成周线仍持有', '按已完成周线的震荡动作观察。', 'holding')
      : card('OSC_POST_FLAT', '周线参考空仓', '最近已完成周线未持仓', '按已完成周线的震荡动作观察。', 'info')
  } else if (phase === 'post') {
    c = held
      ? card('OSC_POST_HOLD', '收盘已定稿持仓', '收盘定稿，持仓延续至下一交易日', '按最后一根已完成 K 线结算。', 'holding')
      : card('OSC_POST_FLAT', '空仓等待中', '收盘未建仓，已定稿', '按最后一根已完成 K 线定稿。', 'info')
  } else {
    c = held
      ? card('OSC_OPEN_HOLD', '参考持仓中', '', '建仓价来自当前周期的历史参考记录，浮动盈亏随当前价格变化。', 'holding')
      : card('OSC_OPEN_FLAT', '空仓观望', positive(f.oscLine) ? '回落至吸筹价 ' + f.oscLine.toFixed(2) + ' 即建仓' : '等待下次建仓触发', '当前周期的震荡策略为空仓。', 'info')
  }
  if (held && positive(f.latestTrade?.buyPrice)) addEntry(c, f, '页面参考价')
  else if (!held && positive(f.oscLine)) addPrice(c, '吸筹价', f.oscLine, '震荡建仓基准')
  const target = f.period === '1w' && positive(f.weeklyTarget) ? f.weeklyTarget : f.target
  if (held && f.targetType === 'target' && positive(target)) addPrice(c, '目标价', target, '触及即清仓')
  c.cycle = newowOscCycleCopy(f)
  return c
}

function trendCard(f: NewowPublicTradeFacts): TradeStateCard {
  const id = newowPublicTrendState(f)
  if (id === 'S0a') return card(id, '加载中', '正在获取日线信号', '尚未收到日线趋势事实。')
  if (id === 'S0b') return card(id, '待计算', '当日趋势状态待确认', '日线趋势、当日曾触发建仓标志及交易时段均须有同一时点的事实。')
  if (id === 'PRE' || id === 'CLOSED' || id === 'BREAK') {
    const held = f.latestTrade === undefined ? undefined : f.latestTrade?.holding === true && positive(f.latestTrade.buyPrice)
    const c = phaseCard(f, id, held)
    if (id === 'CLOSED' && held) addEntry(c, f, '页面参考价')
    return c
  }
  if (id === 'S1') {
    const c = card(id, '参考持仓中', '', '已按页面参考口径建仓，建仓价见历史参考记录。', 'holding')
    c.action = '建仓 买入'
    addEntry(c, f, '触发价 · 页面参考口径', f.latestTrade?.buyBarIsLive === true)
    return c
  }
  if (id === 'S7_HOLD' || id === 'S7_WAIT') {
    const c = id === 'S7_HOLD'
      ? card(id, '参考持仓中', '收盘已定稿持仓', '配对明细见历史参考记录。', 'holding')
      : card(id, '空仓等待中', '收盘未建仓，已定稿', '配对明细见历史参考记录。', 'info')
    if (id === 'S7_HOLD' && f.latestTrade === null) {
      c.action = '建仓 买入'
      addPrice(c, '建仓价', null, '触发价 · 页面参考口径')
    }
    if (id === 'S7_HOLD' && f.latestTrade === undefined) c.detail = '历史参考交易记录待确认。'
    if (typeof f.volumeConfirmed === 'boolean' && positive(f.volumeRatio)) {
      c.volumeHint = '今日' + (f.volumeConfirmed ? '放量' : '缩量') + '触发（量比 ' + f.volumeRatio.toFixed(2) + 'x）' + (f.volumeConfirmed ? '。' : '，可靠性偏低。')
    }
    return c
  }
  let c: TradeStateCard
  if (id === 'S2') {
    c = card(id, '盘中震荡', '今日尚未触发建仓条件', f.clock?.phase === 'near_close' ? '已进入收盘确认窗口，仍未触发建仓条件。' : '进入收盘确认窗口后判断建仓是否成立。')
    addPrice(c, '建仓触发价', f.trendLine, '当日有效 · 今日未触发')
  } else if (id === 'S3') {
    const left = countdown(f.clock?.minutesToConfirm)
    c = card(id, '待确认', left ? '距确认还有 ' + left : '等待临近收盘确认', '建仓条件已满足，确认前仍为参考。', 'warning')
    addPrice(c, '参考价', f.price, '参考 · 仍可能变')
  } else if (id === 'S4') {
    c = card(id, '今日曾触发', '今日曾触发，现价已回落至趋势判定线下方', '等待收盘确认窗口，今日触发记录保留至收盘。')
    addPrice(c, '建仓触发价', f.trendLine, '当日有效 · 今日曾触发')
  } else if (id === 'S5') {
    c = card(id, '今日曾触发 · 未成立', '已进入收盘确认窗口，本次触发尚未成立', '收盘前若重回趋势判定线上方，仍可能转为待收盘定稿。')
    addPrice(c, '建仓触发价', f.trendLine, '当日有效 · 尚未成立')
  } else {
    c = card(id, '待收盘定稿', '已进入确认窗口，当前仍在趋势判定线上方', '按收盘数据定稿。', 'info')
    addPrice(c, '参考价', f.price, '参考')
  }
  if (id === 'S2' || id === 'S4' || id === 'S5') c.scope = '日线 · 趋势口径'
  if (f.period !== '1d') c.scopeHint = '本卡为日线趋势口径，持仓与配对见所选周期历史参考记录。'
  if (id !== 'S2' && typeof f.volumeConfirmed === 'boolean' && positive(f.volumeRatio)) {
    c.volume = { label: (f.volumeConfirmed ? '放量 ' : '缩量 ') + f.volumeRatio.toFixed(2) + 'x', weak: !f.volumeConfirmed }
  }
  return c
}

function weekCard(f: NewowPublicTradeFacts): TradeStateCard {
  const w = f.week
  if (!f.ready || !w || !w.key || typeof w.triggered !== 'boolean' || typeof w.closed !== 'boolean' ||
      !positive(f.trendLine) || (!w.triggered && !w.signal)) {
    return card('W0', '周线待核验', '缺少本周完整触发依据', '需要交易日历、同合约周线和已完成分钟序列。')
  }
  const result = w.triggered
    ? w.closed
      ? card('W4', '本周触发已定稿', '已收周 · 保留本周建仓触发记录', '触发记录与实际周线参考仓位独立。', 'holding')
      : card('W3', '本周曾触发', '等待收周确认 · 仅预览', '周内回落后仍保留记录，进入下一交易周重新判定。', 'warning')
    : w.signal === 'hold'
      ? card('W2', '周线持仓中', '已完成周线仍持有', '参考状态来自已完成周线。', 'holding')
      : card('W1', '等待周线建仓', '本周尚未触发', '按已完成分钟收盘价是否上穿上周判定线观察。', 'info')
  result.scope = '周线 · ' + w.key + ' 起'
  addPrice(result, '建仓触发价', f.trendLine, '上周趋势判定线')
  addPrice(result, '当前参考价', f.price, '已完成行情')
  if (result.id === 'W1' && w.distance && /^-?\d+\.\d{2}$/.test(w.distance)) {
    result.scopeHint = '距触发价 ' + w.distance + '%'
  }
  return result
}

export function newowPublicTradeCard(f: NewowPublicTradeFacts): TradeStateCard {
  return f.kind === 'osc' ? oscCard(f) : f.period === '1w' ? weekCard(f) : trendCard(f)
}

/** Workstation signal phases never establish a position or mark an account to market. */
export function workstationTradeCard(f: NewowPublicTradeFacts): TradeStateCard {
  const state = newowPublicTradeCard(f)
  const id = state.id
  if (id === 'OSC_REFERENCE_UNKNOWN') return card(id, '仓位未核验', '', '需要同周期、同合约且覆盖当前交易日的回测。')
  if (id.startsWith('OSC_') && f.latestTrade !== undefined) {
    const result = card(id, '震荡 · 回测' + (f.latestTrade?.holding ? '持多' : '空仓'),
      state.cycle ?? '', '持仓与已平仓明细取自同一回测。通道价仅作观察。')
    if (f.latestTrade?.holding && positive(f.target)) addPrice(result, '目标价', f.target, '通道观察')
    return result
  }
  if (id === 'S1' || id === 'S7_HOLD' || id === 'S7_WAIT' || id === 'W2') {
    const name = id === 'S7_WAIT' ? '日线等待' : id === 'W2' ? '周线持有信号' : '日线持有信号'
    return { ...card(id, name, id === 'S1' ? '盘中预览' : '已完成周期', '策略信号与回测仓位分别展示。'),
      volumeHint: state.volumeHint, prices: id === 'W2' ? state.prices : [] }
  }
  if (id === 'W4') state.detail = '策略触发与回测成交独立。'
  if (id === 'PRE' || id === 'CLOSED' || id === 'BREAK') {
    return card(id, state.badge, '回测仓位以已核验成交为准', '时段来自交易日历。')
  }
  if (state.scopeHint && !id.startsWith('W')) state.scopeHint = '日线信号独立于所选周期回测。'
  return state
}
