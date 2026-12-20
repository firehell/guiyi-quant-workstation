import type { NewowProductBar, NewowProductSectionResponse } from '../types/newowProduct'
import type { NewowDecisionV2 } from '../types/newowDecisionV2'
import { previewInstant } from './candidatePreviewInstant.ts'
import { deriveBasisDecision, type BasisDecision, type DecisionBasis } from './newowBasisDecision.ts'
import { newowStarMarks } from './newowStarMarks.ts'
import { chartCautionMarks, cautionPriceRow } from './newowChartCaution.ts'

type Chart = NewowProductSectionResponse<'chart'>
export interface ChartStudy {
  version: 'newow_chart_study_v1'
  guard_version: 'newow_signal_guard_v3532_v1'
  risk_hits: GuardHit[] | null
  strategy: string
  frequency: string
  reference_model_version: string
  physical_contract: string
  segment_id: string
  calculation_segment_id: string
  bar_end: string
  executable: false
  since: string
  through: string
  entry: null | { entry_signal_id: string; mark_bar_end: string; mark_change_pct: string; entry_reference_price: string; entry_bar_end: string; entry_source: string }
  closed: Array<{
    reference_trade_id: string; physical_contract: string; segment_id: string; calculation_segment_id: string
    entry_source: string; entry_bar_end: string; entry_reference_price: string
    exit_source: string; exit_bar_end: string; exit_reference_price: string; reference_return_pct: string
  }>
  page_version: string
  ordinary: null | { cumReturn: string; tradeCount: number }
}

function atOrBefore(a: string, b: string) {
  const x = previewInstant(a), y = previewInstant(b)
  return x !== null && y !== null && x <= y
}
function same(a: string, b: string) {
  return previewInstant(a) !== null && previewInstant(a) === previewInstant(b)
}

export function checkedStudy(s: ChartStudy, chart: Chart, fusion: boolean) {
  const tail = chart.value?.bars.at(-1)
  const id = chart.meta.identity
  const gap = id.formula_versions.includes('newow_gap_fill_price_v1')
  const model = fusion ? 'newow_dual_fusion_gap_fill_reference_v1' : chart.meta.reference_model_version
  const page = fusion ? 'newow_unified_trueup_gap_fill_v1' : id.strategy === 'oscillation'
    ? 'newow_unified_trueup_page_v1' : 'newow_page_performance_v3475_gap_fill_v1'
  const sources = fusion ? ['trend','oscillation'] : [id.strategy]
  const decimal = (v: unknown) => typeof v === 'string' && /^-?\d+(?:\.\d+)?$/.test(v) && Number.isFinite(Number(v))
  const e = s.entry, o = s.ordinary
  if (!tail?.completed || !tail.observation_eligible || s.version !== 'newow_chart_study_v1' || s.executable !== false ||
    s.guard_version !== 'newow_signal_guard_v3532_v1' ||
    (s.risk_hits !== null && (!Array.isArray(s.risk_hits) || s.risk_hits.length > 3 || s.risk_hits.some(h => {
      const b = chart.value?.bars.at(-1 - h.ago)
      return !['逃顶','小心','J减仓'].includes(h.label) || !Number.isInteger(h.ago) || h.ago < 0 ||
        h.ago > (h.label === 'J减仓' ? 3 : 5) || !b || !same(h.end, b.bar_end) || b.trading_day !== h.day ||
        b.calculation_segment_id !== tail.calculation_segment_id || b.physical_contract !== tail.physical_contract ||
        b.segment_id !== tail.segment_id
    }))) ||
    (fusion && id.strategy !== 'trend') || (id.strategy !== 'oscillation' && !gap) ||
    s.strategy !== (fusion ? 'dual_fusion' : id.strategy) || s.frequency !== id.frequency ||
    s.reference_model_version !== model || s.page_version !== page ||
    s.physical_contract !== tail.physical_contract || s.segment_id !== tail.segment_id ||
    s.calculation_segment_id !== tail.calculation_segment_id || !same(s.bar_end, tail.bar_end) ||
    !atOrBefore(tail.bar_end, chart.meta.as_of) || s.through !== tail.trading_day ||
    !/^\d{4}-\d\d-\d\d$/.test(s.since) || s.since > s.through ||
    !Array.isArray(s.closed) || s.closed.some(row =>
      !row.reference_trade_id || !row.physical_contract || !row.segment_id || !row.calculation_segment_id ||
      !sources.includes(row.entry_source) || !sources.includes(row.exit_source) ||
      !atOrBefore(row.entry_bar_end, row.exit_bar_end) || !atOrBefore(row.exit_bar_end, tail.bar_end) ||
      !decimal(row.reference_return_pct) || !decimal(row.entry_reference_price) || Number(row.entry_reference_price) <= 0 ||
      !decimal(row.exit_reference_price) || Number(row.exit_reference_price) <= 0) ||
    (e !== null && (!e.entry_signal_id || !same(e.mark_bar_end, tail.bar_end) ||
      !decimal(e.mark_change_pct) || !atOrBefore(e.entry_bar_end, tail.bar_end) ||
      !decimal(e.entry_reference_price) || Number(e.entry_reference_price) <= 0 ||
      !sources.includes(e.entry_source))) ||
    (o !== null && (!Number.isInteger(o.tradeCount) || o.tradeCount < 0 ||
      typeof o.cumReturn !== 'string' || !o.cumReturn.trim() || !Number.isFinite(Number(o.cumReturn))))) {
    throw new Error('牛哇参考状态与主图不一致')
  }
  return s
}

/** The chart is the owner. Each frequency retains its own calculation segment. */
export function verifyDecision(chart: Chart, decision: NewowDecisionV2, fusion = false) {
  const tail = chart.value?.bars.at(-1), id = chart.meta.identity
  const cd = decision.cdv2
  if (!tail || !same(cd.as_of, chart.meta.as_of)) throw new Error('牛哇截止冲突')
  for (const axis of id.strategy === 'main_rise' ? ['main_rise', 'trend', 'oscillation'] : ['trend', 'oscillation']) {
    for (const [role, frequency] of [['week','1w'], ['day','1d'], ['m60','60m']] as const) {
      const items = (axis === 'main_rise' ? decision.main_rise_facts ?? [] : cd.facts).filter(f => f.role === axis + '_' + role)
      const f = items[0]
      if (items.length !== 1 || f?.frequency !== frequency) throw new Error('牛哇周期冲突')
      if (f.status !== 'ready') continue
      if (f.source_category !== 'canonical_strategy_replay' || !f.bar_end || !atOrBefore(f.bar_end, cd.as_of) ||
        f.physical_contract !== tail.physical_contract || f.segment_id !== tail.segment_id || !f.calculation_segment_id ||
        !f.formula_versions || f.formula_versions.includes('newow_gap_fill_price_v1') !== (axis !== 'oscillation') ||
        (frequency === id.frequency && (!same(f.bar_end, tail.bar_end) || f.calculation_segment_id !== tail.calculation_segment_id))) {
        throw new Error('牛哇策略来源冲突')
      }
      if (axis !== id.strategy || frequency !== id.frequency) continue
      const last = chart.value!.actions.filter(a => a.calculation_segment_id === tail.calculation_segment_id &&
        a.physical_contract === tail.physical_contract && a.segment_id === tail.segment_id).at(-1)
      const signal = f.last_signal
      if (last && (!signal || signal.action_id !== last.signal_id || signal.kind !== last.kind ||
          !same(signal.bar_end, last.bar_end) || signal.price !== last.reference_price)) throw new Error('牛哇主图动作冲突')
    }
  }
  const path = decision.daily_weekly_path
  const source = path?.history?.source
  const prices = decision.prices
  const own = (item: { physical_contract: string; segment_id: string; calculation_segment_id: string; frequency?: string; bar_end: string }) =>
    item.physical_contract === tail.physical_contract && item.segment_id === tail.segment_id &&
    !!item.calculation_segment_id && atOrBefore(item.bar_end, chart.meta.as_of) &&
    (item.frequency !== id.frequency || item.calculation_segment_id === tail.calculation_segment_id)
  if (prices && (!same(prices.as_of, cd.as_of) || !own(prices.current_price) ||
      prices.current_price.source_category !== 'canonical_completed_close' ||
      (prices.previous_close && !own(prices.previous_close)) ||
      [prices.shared, prices.status_card].some(surface => [surface.target, surface.absorb].some(p =>
        p && (!own(p) || p.source_category !== 'canonical_channel' || !p.branch || !p.display_value ||
          (p.frequency === prices.current_price.frequency && p.calculation_segment_id !== prices.current_price.calculation_segment_id)))))) {
    throw new Error('牛哇参考价来源冲突')
  }
  const period = ['1d','1w','60m'].includes(id.frequency) ? id.frequency : '60m'
  if (path && (!same(path.as_of, cd.as_of) || path.periods.some(row =>
      [row.current, row.cost, row.target].some(item => item && !own(item))) ||
      (source && (!own(source) || source.frequency !== period || source.strategy !== (fusion ? 'fusion' : id.strategy) ||
        (source.reference_price_policy === 'newow_gap_fill_price_v1') !== (fusion || id.strategy !== 'oscillation') ||
        (period === id.frequency && !same(source.bar_end, tail.bar_end)))))) {
    throw new Error('牛哇路径与主图不一致')
  }
  return decision
}

type GuardHit = { label: '逃顶' | '小心' | 'J减仓'; ago: number; day: string; end: string }

export function applySignalGuard(decision: BasisDecision, hits: GuardHit[]) {
  const latest = (label: GuardHit['label']) => hits.filter(h => h.label === label && Number.isInteger(h.ago) &&
    h.ago >= 0 && h.ago <= (label === 'J减仓' ? 3 : 5)).sort((a,b) => a.ago - b.ago)[0]
  const escape = latest('逃顶'), care = latest('小心'), reduce = latest('J减仓')
  const reasons = escape ? [escape] : care && reduce ? [care, reduce] : []
  if (decision.action !== '建仓' || !reasons.length) return decision
  const detail = reasons.map(h => h.label + ' ' + h.day + '（' + h.ago + ' 根前）').join('、')
  return { ...decision, action: '等待', strength: 'tip' as const, strengthName: '提示',
    guard: { version: 'newow_signal_guard_v3532_v1', executable: false, reasons,
      guardBarsAgo: reasons[0]!.ago, guardDate: reasons[0]!.day, guardLabel: reasons.map(h => h.label).join('+') },
    reason: '建仓提示已转为等待 · ' + detail, strengthText: '风险信号只影响页面解释，保留原策略动作',
    stance: { label: '等待', color: '#ff9500', risk: 'cautious' as const } }
}

export function guardedDecision(chart: Chart | null, value: NewowDecisionV2 | null, strategy: string,
  basis: DecisionBasis, dominant: 'trend' | 'oscillation' | null, study?: ChartStudy | null) {
  const decision = deriveBasisDecision(value, strategy, basis, dominant)
  const data = chart?.value, tail = data?.bars.at(-1)
  // Standalone historical explanations can have no chart at all. Preserve
  // their original basis, without deriving risk markers from a different chart.
  if (chart && !data) return decision
  if (!decision || !data || !tail || !chart || !value || !same(chart.meta.as_of, value.cdv2.as_of) ||
    tail.physical_contract !== decision.directionFact.physical_contract ||
    tail.segment_id !== decision.directionFact.segment_id) return null
  if (decision.action !== '建仓') return decision
  if (study !== undefined) return study?.risk_hits ? applySignalGuard(decision, study.risk_hits) : null
  // Matched charts can have holes. Do not bridge a missing frame or a roll.
  const bars: NewowProductBar[] = []
  for (let i = data.bars.length - 1, j = data.frames.length - 1; i >= 0; --i, --j) {
    const b = data.bars[i]!
    if (b.bar_end !== data.frames[j]?.bar_end || !b.completed || !b.observation_eligible ||
      b.physical_contract !== tail.physical_contract || b.segment_id !== tail.segment_id ||
      b.calculation_segment_id !== tail.calculation_segment_id || !atOrBefore(b.bar_end, chart.meta.as_of)) break
    bars.push(b)
  }
  bars.reverse()
  if (bars.length < 2) return null
  const hits: GuardHit[] = []
  const add = (label: GuardHit['label'], index: number) => {
    const b = bars[index]!
    hits.push({ label, day: b.trading_day, end: b.bar_end, ago: bars.length - 1 - index })
  }
  for (const star of newowStarMarks(bars.map(b => ({ open: +b.open, high: +b.high, low: +b.low, close: +b.close })))) {
    if (star.text.startsWith('★S')) add('逃顶', star.index)
  }
  const cautions = new Set(chartCautionMarks(bars.map(cautionPriceRow), chart.meta.identity.frequency).map(m => m.bar_end))
  const reduce = new Set(data.reduce_ends)
  bars.forEach((bar, i) => {
    if (cautions.has(bar.bar_end)) add('小心', i)
    if (reduce.has(bar.bar_end)) add('J减仓', i)
  })
  return applySignalGuard(decision, hits)
}
