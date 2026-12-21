import type { BoardRow } from './marketHomeBoard.ts'

export interface SpotQuote {
  price: string
  date: string
  unit: string
  instrument: string
  published?: string
  source?: string
  code?: string
}
export type SpotSource = 'rqdata' | 'sunsirs'
export type SpotTable = Partial<Record<SpotSource, Record<string, SpotQuote>>>

const codes: Record<string, string> = { au: 'AU9999.SGEX', ag: 'AG9999.SGEX', ic: '000905.XSHG', im: '000852.XSHG' }
const rqUnits: Record<string, string> = { au: '元/克', ag: '元/千克', ic: '点', im: '点' }
const units: Record<string, string> = { ...rqUnits, fg: '元/平方米', i: '元/湿吨', jd: '元/公斤', lh: '元/公斤' }
const mismatch: Record<string, string> = {
  fg: '平方米与吨不可直接比较', i: '湿吨与干吨不可直接比较', sh: '液碱与折百价规格不同',
  j: '焦炭等级不同', fu: '燃料油规格不同',
}
const pending = new Set(['ao', 'ap', 'cj', 'pk', 'ec', 'sc'])

export function spotReference(row: Pick<BoardRow, 'symbol' | 'price' | 'quoteDay' | 'contract'>, tables: SpotTable, boardDay: string) {
  const key = row.symbol
  const rq = Object.hasOwn(rqUnits, key)
  const q = (rq ? tables.rqdata : tables.sunsirs)?.[key]
  const empty = { spot: null, basis: null, basisRate: null, spotDay: '', note: '' }
  if (pending.has(key)) return { ...empty, note: '参考价格来源待确认' }
  const source = rq ? '米筐' : '生意社'
  if (!q || (rq ? q.source !== 'rqdata' || q.code !== codes[key] : q.source === 'rqdata') || typeof q.price !== 'string' || !/^\d{1,10}(\.\d{1,8})?$/.test(q.price) || Number(q.price) <= 0
    || typeof q.instrument !== 'string' || !q.instrument || q.unit !== (units[key] ?? '元/吨')
    || !/^\d{4}-\d{2}-\d{2}$/.test(q.date) || !Number.isFinite(Date.parse(q.date))
    || new Date(q.date).toISOString().slice(0,10) !== q.date) return { ...empty, note: source + '暂无有效报价' }

  const multiplier = key === 'jd' ? 500 : key === 'lh' ? 1000 : 1
  const unit = multiplier === 500 ? '元/500千克' : multiplier === 1000 ? '元/吨' : q.unit
  const detail = [source, q.instrument, q.date + (q.published ? ' ' + q.published : ''), q.price + ' ' + q.unit,
    multiplier > 1 ? '折算为' + unit : '', rq ? '' : '地区未单列'].filter(Boolean).join(' · ')
  // Decimal fixed-point arithmetic for display only, never an execution price.
  const scale = 100_000_000n
  const fixed = (text: string) => {
    const [whole, fraction = ''] = text.split('.')
    return BigInt(whole!) * scale + BigInt(fraction.padEnd(8, '0'))
  }
  const benchmark = fixed(q.price) * BigInt(multiplier)
  const result = { ...empty, spot: Number(benchmark) / Number(scale), spotDay: q.date }
  const reason = mismatch[key] || (!row.quoteDay || row.quoteDay !== q.date || q.date !== boardDay
    ? '与当前期货交易日不一致' : '')
  if (reason || !row.contract || !row.price || row.price <= 0 || !/^\d{1,10}(\.\d{1,8})?$/.test(String(row.price))) {
    return { ...result, note: detail + ' · ' + (reason || '期货报价待核验') + '，不计算基差' }
  }
  const difference = benchmark - fixed(String(row.price))
  return { ...result, basis: Number(difference) / Number(scale), basisRate: Number(difference) / Number(benchmark),
    note: detail + ' · 参考基差按现货减期货最新价计算' }
}
