import type { PortfolioConfig, PortfolioSummary } from '@/api/htdyPortfolios'
import { products, directions, policies } from '@/api/htdyPortfolios'

const amount = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const rate = new Intl.NumberFormat('zh-CN', { style: 'percent', minimumFractionDigits: 2, maximumFractionDigits: 2 })
const timestamp = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium',
})

export const money = (value: string | number | null) => value == null ? '—' : amount.format(Number(value))
export const pct = (value: string | null) => value == null ? '—' : rate.format(Number(value))
export const localTime = (value: string) => timestamp.format(new Date(value))
export const title = (row: PortfolioSummary) => row.label + ' · ' + row.run_id.slice(0, 8)

export function describe(config: PortfolioConfig) {
  const groups = new Map<string, string[]>()
  for (const [key, name] of Object.entries(products)) {
    const product = key as keyof typeof products
    const mode = config.modes[product]
    const label = config.frequencies[product] + ' ' + directions[mode]
    if (!groups.has(label)) groups.set(label, [])
    groups.get(label)!.push(name)
  }
  if (groups.size === 1) return '全部 ' + [...groups.keys()][0]
  return [...groups].map(([label, names]) => names.join('、') + ' ' + label).join(' · ')
}

export function conditions(c: PortfolioConfig) {
  return [
    c.risk_policy && c.risk_policy !== 'none' ? policies[c.risk_policy] : '',
    c.commission && Number(c.commission) !== 1 ? '手续费 ×' + c.commission : '',
    c.delay !== undefined && c.delay !== 2 ? '延迟 ' + c.delay + ' 秒' : '',
    c.max_positions !== undefined && c.max_positions < 6 ? '最多 ' + c.max_positions + ' 品种' : '',
    c.max_lots !== undefined && c.max_lots < 100 ? '单笔最多 ' + c.max_lots + ' 手' : '',
    c.max_margin && Number(c.max_margin) < 1 ? '预估保证金 ≤ 上次标记权益的 ' + pct(c.max_margin) : '',
  ].filter(Boolean).join(' · ')
}
