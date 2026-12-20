import type { BasisDecision } from './newowBasisDecision'
import type { NewowProductSectionResponse } from '../types/newowProduct'
import type { NewowDecisionV2 } from '../types/newowDecisionV2'
import type { ChartStudy } from './newowChartStudy'

export function changeCondition(r: BasisDecision) {
  const { dirFull: d, execFull: e } = r
  switch (r.row) {
    case 'UU': return 'guard' in r ? '两周期仍为建仓，且风险否决解除后，才恢复建仓提示' :
      d + '或' + e + '出现清仓，建仓提示随之结束'
    case 'DU': return d + '转建仓后复核风险，或' + e + '转清仓后改为空仓'
    case 'DD':
    case 'DN': return d + '先转建仓再看' + e + '，仅' + e + '转强仍有分歧'
    case 'UD':
    case 'UN': return d + '保持建仓且' + e + '转建仓，再检查风险否决'
    case 'N': return '等待' + d + '出现已完成的建仓或清仓信号'
  }
}

// The anchor follows the selected strategy's pinned backtest position, never a broker position.
export function decisionAnchor(study: ChartStudy | null | undefined, decision: NewowDecisionV2 | null) {
  if (study?.account?.status !== 'ready' || !decision?.prices) return null
  const target = !!study.account.opened
  const source = target ? decision.prices.shared.target : decision.prices.shared.absorb
  if (!source || !source.display_value || !(Number(source.display_value) > 0) ||
      source.physical_contract !== study.physical_contract || source.segment_id !== study.segment_id ||
      (source.frequency === study.frequency && source.calculation_segment_id !== study.calculation_segment_id)) return null
  return { label: target ? '目标' : '吸筹', source }
}

export function decisionEvidence(chart: NewowProductSectionResponse<'chart'> | null) {
  const rows = chart?.value?.bars ?? []
  const tail = rows.at(-1)
  const owner = (b: {physical_contract: string; segment_id: string; calculation_segment_id: string}) =>
    b.physical_contract === tail?.physical_contract && b.segment_id === tail.segment_id &&
    b.calculation_segment_id === tail.calculation_segment_id
  const recent = rows.slice(-6)
  const valid = recent.length === 6 && recent.every(b => owner(b) && b.completed && b.observation_eligible &&
    Number.isFinite(b.volume) && b.volume >= 0)
  const mean = valid ? recent.slice(0,-1).reduce((sum,b) => sum + b.volume, 0) / 5 : 0
  const caution = chart?.value?.caution_events?.filter(e => owner(e) && (e.detail_visible || e.display_state === 'invalidated') && e.frequency === chart.meta.identity.frequency)
    .sort((a,b) => Date.parse(b.peak_bar_end) - Date.parse(a.peak_bar_end)) ?? []
  return { volumeRatio: tail && mean > 0 ? (tail.volume / mean).toFixed(2) : null, caution }
}
