import type { Attribution } from '../api/simulationCenter'

const strategies: Record<string, string> = { htdy_60m: '火天大有 60m', subing_portfolio_16: '苏冰（原 16 品种，已归档）' }
const reasons: Record<string, string> = {
  ENTRY_MET: '入场条件满足', HTDY_BUY: '60m 买入', HTDY_SELL: '60m 卖出', HTDY_REVERSAL: '60m 反向信号',
  DAY_LOSS: '账户日亏限制', ROUND_LOSS: '单笔亏损限制', FIXED_STOP: '固定止损',
  DAY_END_NONPOSITIVE: '尾盘净收益非正', ONE_LOT_ORDINARY_EXIT: '策略退出',
  MARGIN_LIMIT: '保证金上限', INSUFFICIENT_FUNDS: '可用资金不足', ROUND_LOSS_BUDGET: '单笔风险超预算',
  DAY_LOSS_BUDGET: '日亏风险超预算', DAY_HALTED: '当日禁止开仓', DAY_END_NO_OPEN: '尾盘禁止开仓',
  ADMISSION_OR_RISK_NOT_PROVEN: '准入或风险条件未满足', PLANNED_STOP_RISK_OVER_BUDGET: '计划止损超预算',
}
const states: Record<string, string> = {
  ARCHIVED: '已归档', QUERY_RETRY: '查询重试', RECONNECTING: '重新连接', MANUAL_REQUIRED: '等待人工处理',
  WAITING_SESSION: '休市等待', RECONCILING: '重新对账',
  RUNNING: '模拟执行中', OBSERVING: '仅账户观察', REGISTERED: '已登记', STALE: '执行证据过期',
  CONNECTING: '连接中', STOPPED: '已停止', READBACK_FAILED: '对账失败', OBSERVER_FAILED: '观察异常',
}
export const pilotLabel = (state: string) => states[state] ?? state
export const strategyLabel = (key?: string) => key ? strategies[key] ?? key : '归属未知'
export const reasonLabel = (items: string[]) => items.map(code => reasons[code] ?? code).join('、')
export function traceLabel(trace?: Attribution) {
  if (!trace) return '归属未知'
  return [strategyLabel(trace.strategy), trace.trigger === 'RISK' ? '风控' : '策略', reasonLabel(trace.reasons)].join(' · ')
}
