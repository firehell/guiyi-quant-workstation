import type { HtdyPaperAccount } from '../../api/simulationCenter.ts'
import type { SubingPortfolioStatus } from '../../api/subingPortfolio.ts'
import { formatDecimalText } from '../../utils/marketDisplay.ts'
import { isJournalDay, isJournalIdentity, journalFillLink } from '../../utils/journalRoutes.ts'

export const accountViews = [['overview', '账户概览'], ['positions', '持仓'], ['fills', '成交'], ['performance', '绩效']] as const
export type AccountView = typeof accountViews[number][0]

export function money(value?: string | null) {
  const text = typeof value === 'string' ? formatDecimalText(value, { grouping: true }) : '—'
  return text === '—' ? text : '¥ ' + text
}

export function color(value?: string | null) {
  return Number(value) > 0 ? 'sim-gain' : Number(value) < 0 ? 'sim-loss' : ''
}

export const valuationLabels = {
  INITIAL: '初始资金', SETTLEMENT: '账本日结', LEDGER: '账本余额', MINUTE: '分钟估算', MISSING: '估值待核验',
}
export const runtimeLabels: Record<string, string> = {
  RUNNING: '运行中', RUNNING_WAITING_DAY_SESSION: '等待日盘', RUNNING_PARTIAL: '部分品种就绪',
  OBSERVING_TERMS_BLOCKED: '交易参数未就绪', WAITING_SETTLEMENT: '等待结算', SETTLED: '当日已结算',
  RUNNING_ROLL_PENDING: '等待换月', STOPPED: '已停止', BLOCKED: '运行受阻', STALE: '心跳已超时',
  UNKNOWN: '运行状态待核验',
}

export function htdyStatus(snapshot: HtdyPaperAccount, now = Date.now()) {
  const runtime = snapshot.runtime
  const heartbeat = Date.parse(runtime?.heartbeat_at ?? '')
  if (!runtime || !Number.isFinite(heartbeat) || heartbeat > now || !Object.hasOwn(runtimeLabels, runtime.status)
    || (runtime.status === 'RUNNING' && runtime.ready !== 4)) return 'UNKNOWN'
  return now - heartbeat >= 90_000 ? 'STALE' : runtime.status
}

export function htdyCurrent(status: string) {
  return ['RUNNING', 'RUNNING_WAITING_DAY_SESSION', 'WAITING_SETTLEMENT', 'SETTLED'].includes(status)
}

export function htdyValuation(snapshot: HtdyPaperAccount) {
  return ['INITIAL', 'SETTLEMENT', 'LEDGER', 'MINUTE'].includes(snapshot.valuation)
    && money(snapshot.metrics?.equity) !== '—' ? snapshot.metrics : null
}

export function isFourAccount(value: HtdyPaperAccount) {
  return value?.source === 'HTDY_LOCAL_PAPER' && value.account === 'FOUR644'
    && isJournalIdentity(value.run_id)
    && Array.isArray(value.positions) && Array.isArray(value.fills) && Array.isArray(value.settlements)
}

export function htdyReview(snapshot: HtdyPaperAccount, fill: HtdyPaperAccount['fills'][number]) {
  if (!isFourAccount(snapshot) || !Number.isSafeInteger(fill.sequence) || fill.sequence <= 0
    || snapshot.fills.filter(row => row.sequence === fill.sequence).length !== 1
    || !isJournalDay(fill.trading_day) || !/^(OI|EB|PK|UR)\d{2}(0[1-9]|1[0-2])$/.test(fill.contract)) return
  return journalFillLink('HTDY_LOCAL_PAPER', snapshot.run_id, fill.trading_day, String(fill.sequence))
}

export function subingCurrent(snapshot: SubingPortfolioStatus) {
  return !!snapshot.run_id && !!snapshot.worker_at && Number.isFinite(Date.parse(snapshot.worker_at))
    && ['RUNNING', 'SESSION_BREAK', 'SESSION_COMPLETE', 'SESSION_CLOSED'].includes(snapshot.status)
}

type FillIdentity = { contract?: string; trading_day?: string | null; fill_id?: string }
export function subingReview(snapshot: SubingPortfolioStatus, fill: FillIdentity, contract: string) {
  const run = snapshot.run_id
  if (snapshot.auto_order !== false || !isJournalIdentity(run)
    || ['HISTORICAL_RESULT', 'SCOPE_HANDOFF_PENDING', 'NOT_STARTED', 'NOT_REGISTERED'].includes(snapshot.status)
    || !/^[A-Z]{1,3}\d{2}(0[1-9]|1[0-2])$/.test(contract) || fill.contract !== contract
    || (snapshot.account.policy?.products && !snapshot.account.policy.products.includes(contract.slice(0, -4).toLowerCase()))
    || (snapshot.simulation && snapshot.simulation.fills.filter(row => row.fill_id === fill.fill_id).length !== 1)
    || !isJournalIdentity(fill.fill_id) || !isJournalDay(fill.trading_day)) return
  return journalFillLink('SUBING_PAPER', run, fill.trading_day, fill.fill_id)
}
