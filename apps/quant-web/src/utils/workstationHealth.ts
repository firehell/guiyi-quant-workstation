import type { RuntimeLiveMarketHealth, PreparationRow, RuntimeHealthResponse, RuntimeMarketCoverage } from '../api/runtime.ts'

export const systemOperationsVersion = 'system-operations-center/v0.3.38'

const labels: Record<string, string> = {
  ok: '正常', closed: '休市', pending: '等待', disabled: '已停用', failed: '失败', degraded: '降级',
  unverified: '待核验', unknown: '未知', not_due: '未到期', lagging: '滞后', stale: '已过期',
  passed: '通过', findings: '有质量问题', missed: '错过执行', stuck: '停滞', not_run: '尚未运行',
  running: '运行中', idle: '空闲', matched: '身份一致', mismatch: '身份不一致',
  invalid: '身份异常', skipped: '已跳过', skipped_busy: '资源占用已跳过',
  completed: '已完成', success: '成功', retained: '已留存', interrupted: '已中断',
}
export function healthLabel(status?: string | null) {
  return status ? labels[status] ?? status : '暂无读回'
}
const components = [
  ['db', 'PostgreSQL Catalog'], ['redis', 'Redis'], ['live_market', '盘中行情'],
  ['after_market', '盘后归档'], ['weekly_audit', '历史质量审计'],
  ['late_provider_recovery', '延迟行情恢复'],
] as const

export function componentRows(health?: RuntimeHealthResponse) {
  if (!health) return []
  return components.filter(([key]) => key in health.components || !['late_provider_recovery', 'weekly_audit'].includes(key)).map(([key, title]) => {
    const fact = health.components[key]
    const diagnostic = fact && 'error_type' in fact ? fact.error_type : null
    return { key, title, status: fact?.status, diagnostic: diagnostic === 'minute_source_unbound' ? '分钟行情源待接入' : diagnostic }
  })
}

export function needsAttention(status?: string) {
  return !status || ['failed', 'degraded', 'unknown', 'unverified', 'stale', 'lagging', 'findings', 'missed', 'stuck', 'invalid', 'mismatch'].includes(status)
}

export function liveCoverageIssue(row: RuntimeMarketCoverage) {
  if (row.first_missing_bar_end && Number.isFinite(Date.parse(row.first_missing_bar_end))) return 'gap'
  if (needsAttention(row.state)) return 'unverified'
  return null
}

export type LiveCoverageFilter = 'gap' | 'unverified'

export function liveCoverageBreakdown(coverage?: Record<string, RuntimeMarketCoverage>) {
  const counts = { gap: 0, unverified: 0 }
  for (const row of Object.values(coverage ?? {})) {
    const issue = liveCoverageIssue(row)
    if (issue) counts[issue] += 1
  }
  return counts
}

export function liveCoverageLocation(filter: LiveCoverageFilter, search?: string) {
  return { name: 'system', hash: '#quality', query: { live_coverage: filter, live_search: search || undefined } }
}

export function marketGapGroups(health?: RuntimeHealthResponse) {
  const groups = new Map<string, number>()
  for (const row of Object.values(health?.components.live_market?.coverage ?? {})) {
    const at = row.first_missing_bar_end
    if (at && Number.isFinite(Date.parse(at))) groups.set(at, (groups.get(at) ?? 0) + 1)
  }
  return [...groups].sort(([a], [b]) => Date.parse(a) - Date.parse(b))
}

/** An unresolved minute may belong to the previous trading day or owner. */
export function coverageWindowLink(product: string, fact: NonNullable<RuntimeHealthResponse['components']['live_market']['coverage']>[string]) {
  const point = fact.first_missing_bar_end
  if (!point || !fact.trading_day || !fact.contract || !fact.sessions?.some(
    window => Date.parse(window.start) < Date.parse(point) && Date.parse(point) <= Date.parse(window.end),
  )) return null
  return { name: 'system', hash: '#quality', query: {
    symbol: product.toLowerCase(), contract: fact.contract, trading_day: fact.trading_day,
    endpoint: point, endpoint_kind: 'minute',
    month: fact.trading_day.slice(0, 7), coverage_day: fact.trading_day, coverage_frequency: '1m',
  } }
}

export function displayCoverage(live?: RuntimeLiveMarketHealth) {
  const rows = live?.coverage ?? {}
  if (!live || live.error_type || !live.configured_enabled || !['ok', 'degraded'].includes(live.status)) return rows
  return Object.fromEntries(Object.entries(rows).map(([product, row]) => [
    product, live.phase_by_product?.[product] === 'CLOSED' && row.state === 'unverified'
      && !row.expected_bar_end && !row.first_missing_bar_end ? { ...row, state: 'closed' } : row,
  ])) as Record<string, RuntimeMarketCoverage>
}

export function coverageLabel(live?: RuntimeLiveMarketHealth) {
  const rows = Object.values(displayCoverage(live))
  if (!live || live.coverage_state !== 'unverified' || !rows.length || rows.length !== live.operational_count
    || !rows.some(row => row.state === 'closed') || rows.some(row => liveCoverageIssue(row))) return live?.coverage_state
  if (rows.every(row => row.state === 'closed')) return 'closed'
  if (rows.some(row => row.state === 'pending')) return 'pending'
  return rows.some(row => row.state === 'ok') ? 'ok' : 'not_due'
}

export function preparationStatus(row: PreparationRow) {
  const values = Object.values(row.units)
  if (values.some(item => ['READBACK_REQUIRED', 'BUDGET_EXCEEDED', 'ADMISSION_TIME_EXCEEDED'].includes(item.status))) return 'blocked'
  return values.length === 7 && values.every(item => item.status === 'READY') ? 'ready' : 'pending'
}

export function orderPreparation(rows: PreparationRow[]) {
  const weight = (row: PreparationRow) => ({ blocked: 0, pending: 2, ready: 4 })[preparationStatus(row)]
    + (row.previous && row.previous !== row.contract ? 0 : 1)
  return [...rows].sort((a, b) => weight(a) - weight(b) || a.product.localeCompare(b.product))
}

export function systemIndicator(health: RuntimeHealthResponse | undefined, now: number) {
  if (!health) return '状态待核验'
  const age = now - Date.parse(health.generated_at)
  if (!Number.isFinite(age) || age > 120_000 || age < -30_000) return '状态待核验'
  const live = health.components.live_market
  const { gap, unverified } = liveCoverageBreakdown(displayCoverage(live))
  if (gap) return `行情缺口 ${gap}`
  if (unverified || needsAttention(live?.status) || (live?.coverage_state && needsAttention(coverageLabel(live)))) return '行情待查'
  if (health.status !== 'ok' || componentRows(health).some(row => needsAttention(row.status))
    || (health.runtime_identity && health.runtime_identity.status !== 'matched')) return '运行待查'
  return '运行状态'
}
