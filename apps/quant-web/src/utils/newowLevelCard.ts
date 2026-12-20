import type { NewowDecisionV2 } from '../types/newowDecisionV2'
import type { NewowDisplayOwner } from './newowSharedPresentation.ts'
import { previewInstant } from './candidatePreviewInstant.ts'

export type LevelFamily = 'trend' | 'oscillation'
type Period = 'week' | 'day' | '60min'
type Status = 'holding' | 'cleared' | 'idle'
export interface LevelSnapshot { status: Status; price?: string | null; date?: string | null }
export type LevelTimeframes = Partial<Record<Period, LevelSnapshot | null>>
export interface NewowLevelInput {
  strategy: string
  decision: NewowDecisionV2 | null
  asOf: string
  owner: Pick<NewowDisplayOwner, 'physicalContract' | 'segmentId' | 'calculationSegmentId' | 'frequency'> | null
  dominant?: LevelFamily | null
  dominantAsOf?: string
  dominantReady?: boolean
}

const periods = [
  { key: 'week', label: '周线', role: 'week', frequency: '1w' },
  { key: 'day', label: '日线', role: 'day', frequency: '1d' },
  { key: '60min', label: '60分', role: 'm60', frequency: '60m' },
] as const
const oscFamily = new Set(['oscillation', 'xichou-lagao', 'osc-test', 'osc-test2', 'osc-test3', 'osc-test4', 'osc-test5'])
const isDual = (strategy: string) => strategy === 'dual' || strategy === 'dual_fusion'

/** v3.5.11 resolvePeriodChainBucket. A ready dual snapshot without a leader uses trend. */
export function levelFamily(strategy: string, dominant?: LevelFamily | 'osc' | null): LevelFamily | null {
  if (isDual(strategy)) return dominant === 'oscillation' || dominant === 'osc' ? 'oscillation' : 'trend'
  if (oscFamily.has(strategy)) return 'oscillation'
  return strategy === 'trend' || strategy === 'huanglantai' ? 'trend' : null
}

/** v3.5.11 deriveLevelFromTf; the all-idle result is hidden by renderLevelCard. */
export function deriveLevelFromTf(tf?: LevelTimeframes | null) {
  const week = tf?.week?.status ?? 'idle'
  const day = tf?.day?.status ?? 'idle'
  const hour = tf?.['60min']?.status ?? 'idle'
  if (week === 'holding') {
    const text = hour === 'holding' ? '周线级别上涨' : '周线级别 · 60分回调'
    return { key: 'week', label: '周线级别', sub: text, text, cls: 'lvl-week', exitKey: '退出看周线', exitWho: '周线转清仓才是级别结束；日线转空为第一预警' }
  }
  if (day === 'holding') {
    const text = hour === 'holding' ? '日线级别反弹' : '日线级别反弹转弱'
    return { key: 'day', label: '日线级别', sub: text, text, cls: 'lvl-day', exitKey: '退出看日线', exitWho: '日线转清仓即离场；60 分转空为第一预警' }
  }
  if (hour === 'holding') return { key: '60min', label: '60分钟级别', sub: '60分钟级别反弹', text: '60分钟级别反弹', cls: 'lvl-min60', exitKey: '退出看60分', exitWho: '60 分转清仓立刻走，只做短线' }
  if (week === 'cleared') return { key: 'none', label: '下跌中', sub: '无反弹级别', text: '下跌中 · 无反弹级别', cls: 'lvl-none', exitKey: '当前状态', exitWho: '空仓等待' }
  if (week === 'idle' && day === 'idle' && hour === 'idle') return { key: 'nosignal', label: '暂无信号', sub: '待信号', text: '暂无信号', cls: 'lvl-none', exitKey: '当前状态', exitWho: '空仓等待' }
  return { key: 'unknown', label: '暂无级别', sub: '周线未表态', text: '暂无级别 · 周线未表态', cls: 'lvl-none', exitKey: '当前状态', exitWho: '等待周线表态' }
}

export function renderLevelCard(tf?: LevelTimeframes | null) {
  if (!tf || !periods.some(({ key }) => tf[key]?.status === 'holding' || tf[key]?.status === 'cleared')) return null
  const cells = periods.map(({ key, label }) => {
    const value = tf[key]
    const status = value?.status ?? 'idle'
    const state = status === 'holding' ? '持股' : status === 'cleared' ? '清仓' : '—'
    const price = value?.price
    const date = value?.date
    const formatted = price != null && Number.isFinite(Number(price)) ? '¥' + Number(price).toFixed(2) : ''
    return { key, label, status, state, detail: formatted && date && date !== '--' ? formatted + '·' + date.slice(5, 10) : formatted }
  })
  return { ...deriveLevelFromTf(tf), cells }
}

const localDate = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' })

/** Adapt normalized same-owner completed replay facts to the page's LAST signal states. */
export function newowLevelTimeframes(input: NewowLevelInput): LevelTimeframes | null {
  const { decision, owner } = input
  const main = input.strategy === 'main_rise' && decision?.main_rise_facts
  const family = main ? 'main_rise' : levelFamily(input.strategy, input.dominant)
  const cutoff = previewInstant(input.asOf)
  if (!family || !decision?.cdv2 || !owner?.physicalContract || !owner.segmentId || cutoff === null ||
      previewInstant(decision.cdv2.as_of) !== cutoff) return null
  if (isDual(input.strategy) && (!input.dominantReady || !input.dominantAsOf || previewInstant(input.dominantAsOf) !== cutoff)) return null

  const tf: LevelTimeframes = {}
  for (const { key, role, frequency } of periods) {
    const matches = (main || decision.cdv2.facts).filter(f => f.role === family + '_' + role)
    if (matches.length > 1) return null
    const fact = matches[0]
    // An unavailable period could outrank every verified holding. Withhold its exit call.
    if (!fact || fact.status !== 'ready') return null
    const end = fact.bar_end ? previewInstant(fact.bar_end) : null
    if (end === null || end > cutoff || fact.frequency !== frequency || fact.source_category !== 'canonical_strategy_replay' ||
        fact.physical_contract !== owner.physicalContract || fact.segment_id !== owner.segmentId ||
        (owner.frequency === frequency && owner.calculationSegmentId && fact.calculation_segment_id !== owner.calculationSegmentId)) return null

    // computeTfStatus reads the latest signal. A FLAT/wait frame after CLEAR stays cleared.
    const signal = fact.last_signal
    if (!signal) {
      if (signal !== null || fact.age !== -1) return null
      tf[key] = { status: 'idle' }
      continue
    }
    const at = previewInstant(signal.bar_end)
    if (at === null || at > end || !signal.action_id || !fact.calculation_segment_id ||
        signal.calculation_segment_id !== fact.calculation_segment_id || (signal.kind !== 'BUILD' && signal.kind !== 'CLEAR')) return null
    tf[key] = { status: signal.kind === 'BUILD' ? 'holding' : 'cleared', price: signal.price,
      date: fact.last_signal_trading_day ?? localDate.format(new Date(signal.bar_end)) }
  }
  return tf
}
