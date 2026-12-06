import type { BarData, KlineBarWindow, KlineMarker } from '../types/market.ts'

export type NewowFillStrategy = 'trend' | 'oscillation'
type NewowFillFrequency = '15m' | '30m' | '60m'

export interface NewowFillRun {
  product: string
  strategy: NewowFillStrategy
  frequency: NewowFillFrequency
  formulaVersion: string
  runId: string
  resultDigest: string
  since: string
  through: string
  contracts: readonly string[]
}

const jm = {
  product: 'jm', since: '2023-01-01', through: '2026-12-02',
  contracts: ['JM2305', 'JM2309', 'JM2401', 'JM2405', 'JM2409', 'JM2501',
    'JM2505', 'JM2509', 'JM2601', 'JM2605', 'JM2609', 'JM2701'],
}
const trend = { ...jm, strategy: 'trend', formulaVersion: 'newow_trend_band_page_v3' } as const
const oscillation = { ...jm, strategy: 'oscillation', formulaVersion: 'newow_oscillation_trueup_kernel111_v1' } as const

const ironOre = {
  product: 'i', since: '2023-01-01', through: '2026-12-02',
  contracts: ['I2305', 'I2309', 'I2401', 'I2405', 'I2409', 'I2501',
    'I2505', 'I2509', 'I2601', 'I2605', 'I2609', 'I2701'],
}
const ironOreTrend = { ...ironOre, strategy: 'trend', formulaVersion: 'newow_trend_band_page_v3' } as const
const ironOreOscillation = { ...ironOre, strategy: 'oscillation', formulaVersion: 'newow_oscillation_trueup_kernel111_v1' } as const

const coke = {
  product: 'j', since: '2023-01-01', through: '2026-12-02',
  contracts: ['J2305', 'J2309', 'J2401', 'J2405', 'J2409', 'J2501',
    'J2505', 'J2509', 'J2601', 'J2605', 'J2609', 'J2701'],
}
const cokeTrend = { ...coke, strategy: 'trend', formulaVersion: 'newow_trend_band_page_v3' } as const
const cokeOscillation = { ...coke, strategy: 'oscillation', formulaVersion: 'newow_oscillation_trueup_kernel111_v1' } as const

const pHistory = {
  product: 'p', since: '2023-01-01', through: '2026-12-02',
  contracts: ['P2305', 'P2309', 'P2401', 'P2405', 'P2409', 'P2501',
    'P2505', 'P2509', 'P2601', 'P2605', 'P2609', 'P2701'],
}
const pTrend = { ...pHistory, strategy: 'trend', formulaVersion: 'newow_trend_band_page_v3' } as const
const pOscillation = { ...pHistory, strategy: 'oscillation', formulaVersion: 'newow_oscillation_trueup_kernel111_v1' } as const

const siHistory = {
  product: 'si', since: '2023-01-01', through: '2026-12-02',
  contracts: ['SI2308', 'SI2309', 'SI2310', 'SI2311', 'SI2401', 'SI2312',
    'SI2402', 'SI2403', 'SI2404', 'SI2405', 'SI2406', 'SI2407',
    'SI2409', 'SI2411', 'SI2412', 'SI2501', 'SI2502', 'SI2503',
    'SI2505', 'SI2506', 'SI2507', 'SI2509', 'SI2511', 'SI2601',
    'SI2605', 'SI2609', 'SI2611', 'SI2612', 'SI2701'],
}
const siOscillation = { ...siHistory, strategy: 'oscillation', formulaVersion: 'newow_oscillation_trueup_kernel111_v1' } as const

// Admission to this list follows verification of a complete native Run.
const registry: readonly NewowFillRun[] = [
  { ...trend, frequency: '15m', runId: 'd7f02e7774e6420cb7b5e34cd91c7ae3',
    resultDigest: 'a4a2005d53b9c868a034687edcd86752fc4608323bacf34fc9eca468d5c51eb5' },
  { ...oscillation, frequency: '15m', runId: 'fe5223fa43d247698e59f0d14f66199e',
    resultDigest: 'd79c8a20d7e358adc0242217487f7393acf0b2c051fa8bb55ea31f4f576102ba' },
  { ...trend, frequency: '30m', runId: 'b81d97fa07a2414494487803aa3aeffe',
    resultDigest: '6c76bf3c92c0eb47cd432131dbb20c3dfced5d81ca62b313aa74bc3be0ad8b46' },
  { ...oscillation, frequency: '30m', runId: '9044f40544f4463195b1cfebe4832717',
    resultDigest: '8fc258b8062d48bf89f8999482c69d51591cc1d7e6e2fd1a063e1dd18ec22c49' },
  { ...trend, frequency: '60m', runId: 'f27f1de13f3b4ad29567ca9faecf7ff1',
    resultDigest: 'b7d26d5ae4c8dbb389828e7a91b3f0d762a766237eb8e3498fc9987cc0e9b75d' },
  { ...oscillation, frequency: '60m', runId: '8a91c65030d145fcb3c53dcbfcb02691',
    resultDigest: '5ea3b6a9ff0af58495c3befc638d209b1444d4c7055b55481518a0cfdbc7d066' },
  { ...ironOreTrend, frequency: '15m', runId: 'd763699785814a30a0d0fc89099b4af1',
    resultDigest: '5ad7e689fc78f94a0be383c2e501605a90153b2e7e78ba86a2b9634d514167b9' },
  { ...ironOreOscillation, frequency: '15m', runId: 'e848cc3a3011419189e33e5e69756564',
    resultDigest: 'b2c873e889203a6f7a9c2db1800069f2aa973bd1ee14f56cde17ae7ac93a13fd' },
  { ...ironOreTrend, frequency: '30m', runId: '574f3cf9508a4df6aa0df5934f149ef1',
    resultDigest: 'afad256d9a51baa03158562a82a2cbb77db0aad234f431659c87356c02b3357e' },
  { ...ironOreOscillation, frequency: '30m', runId: '0ba59cc84808456eaecea12000cc7bd3',
    resultDigest: '2cd0451aab16ded1c3988f64ffde35ceceec384c4b5b80a73225af1b9cece2b9' },
  { ...ironOreTrend, frequency: '60m', runId: 'cbdafe639f6349beac2d1ac23ae1e350',
    resultDigest: 'ac835ea3b3f0a1ff7fcc1d865d64afc1a74a40a0a608592b85b2f9b51922d61c' },
  { ...ironOreOscillation, frequency: '60m', runId: '0633cbe2761f49f1a461597021ef78e2',
    resultDigest: '85ead666d1ce988a92cbf1b87e52537f5bb67bf62314fefbbe492caab85a22ae' },
  { ...cokeTrend, frequency: '15m', runId: '5f90b79041bf400c83160c0082f75366',
    resultDigest: '53d9993502bd10b954ba9a2035db3babf2321789e7cdc6a861c549633bfef773' },
  { ...cokeOscillation, frequency: '15m', runId: '6fb6825711de4d25b83bb6101e3f604d',
    resultDigest: 'e930715ecd443c84ff36be5d86e696177d75db85b73b534bbf8c1be656d9e8f2' },
  { ...cokeTrend, frequency: '30m', runId: '5774f53e1ef449a6b20443a2c2961b34',
    resultDigest: 'f4451e5e752d25f6c2d0dd80e02cfcf5193e46569d8e2ffe4ee1660e619583c2' },
  { ...cokeOscillation, frequency: '30m', runId: '284e1e3818c9450798e2ac4074d68a47',
    resultDigest: 'd187bcfc65eb6e643885c2d4d5a18f9e0f943e3bf92f8a2140d32ab8e3a80369' },
  { ...cokeTrend, frequency: '60m', runId: 'e6743cd01f894dd883eae9a51fc44b4b',
    resultDigest: '19d3b03dbb890f3a845d4d02c54c8369e603022469aa51322469f5f7e3a58ebe' },
  { ...cokeOscillation, frequency: '60m', runId: '1dee9f316a774759b08a9f543b55216e',
    resultDigest: 'a4d1f5bbde2b1e168dba3bc81770b9f8dc8dbbb376cdba3a8c8983f020633831' },
  { ...pTrend, frequency: '15m', runId: '5f71779e937d4b01a92f1a62015d550b',
    resultDigest: 'e272c8ffce040eddf1e07bf4ad3b1857ebc9d4fae1a1535a220d6c3ff531ccd3' },
  { ...pOscillation, frequency: '15m', runId: '2ab27c0bdbe8461bbf78d2eeafef9dc6',
    resultDigest: '48852a3f80a4240f7183f7457f99240f3e01bad45e57d6ae5ddc173c2648a1a7' },
  { ...pTrend, frequency: '30m', runId: '07a89a4309d64dbaba98e7357dbf5dc7',
    resultDigest: '31fed94b222946b0e254ad7177161d1b2b9745f09b0f5882c741b65e8e21ec4d' },
  { ...pOscillation, frequency: '30m', runId: 'f029e4ff3a4149d8bd3f415205c4bfa7',
    resultDigest: '01341779b46ed941c0fb21fc5a9f54c9a36cc10572260244819536423d5d76c1' },
  { ...pTrend, frequency: '60m', runId: 'a9b2d51f5dff46a4963ea8d6a1dfcedb',
    resultDigest: '33061b06d97a6d7814f5ffba86d0e12a1363f3f28c271e96c7de7d91c8baf196' },
  { ...pOscillation, frequency: '60m', runId: '0b34f161154b41bc9979015c03eccca5',
    resultDigest: '2f3c13d16648cf1a8418a3f4353c18d90f426f02f0ba7fcead8ef9f3da9c95f9' },
  { ...siOscillation, frequency: '15m', runId: '544845f4c15d4805a19f140f54bd0093',
    resultDigest: '5368627a55480d4b3687d28d23e434a799ca11e83497b0e4d53bc66ed60ccb93' },
  { ...siOscillation, frequency: '30m', runId: '0653aadb278b4dcba7df97a28a9f3e93',
    resultDigest: '16049aed1d24a8dece8c1a4d3af21753607fc61cb94101e0ad80e994e3bfb991' },
  { ...siOscillation, frequency: '60m', runId: '061c340fc4af4237a6884b4e6cc9af75',
    resultDigest: 'c8741b26f310e06211dc8d6c14aa5490db33f51db8a0e8a16ae7598079ab9453' },
]

export const newowFillStrategyLabel = { trend: '趋势', oscillation: '震荡' } as const

export function matchingNewowFillRuns(product: string, frequency: string) {
  return registry.filter(run => run.product === product && run.frequency === frequency)
}

export interface NewowFillWindow { contract: string; after: string; through: string }

const windowMs = 14 * 86_400_000
const minuteMs = 60_000

function admittedBar(run: NewowFillRun, bar: BarData) {
  return bar.marketSource === 'canonical' && bar.confirmed !== false && !!bar.trading_day
    && bar.trading_day >= run.since && bar.trading_day <= run.through
    && !!bar.physicalContract && run.contracts.includes(bar.physicalContract)
}

export function newowFillWindows(run: NewowFillRun, bars: readonly BarData[], viewport: KlineBarWindow) {
  const from = Date.parse(viewport.from), through = Date.parse(viewport.through)
  if (!Number.isFinite(from) || !Number.isFinite(through) || through < from) return []
  const lookback = Number.parseInt(run.frequency, 10) * minuteMs + minuteMs
  const windows = new Map<string, NewowFillWindow>()
  for (const bar of bars) {
    const end = Date.parse(bar.time)
    if (!(end >= from && end <= through && admittedBar(run, bar))) continue
    const contract = bar.physicalContract!
    for (let start = Math.floor((end - lookback) / windowMs) * windowMs; start < end; start += windowMs) {
      windows.set(contract + ':' + start, {
        contract, after: new Date(start).toISOString(), through: new Date(start + windowMs).toISOString(),
      })
    }
  }
  return [...windows.values()]
}

export interface NewowChartFill {
  native_trade_id: string
  contract: string
  trading_day: string
  chart_bar_end: string
  native_fill_at: string
  modeled_fill_at: string
  position_effect: string
  side: string
  price: string
  quantity: number
}

const beijingTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})

export function newowFillMarkers(run: NewowFillRun, bars: readonly BarData[], fills: readonly NewowChartFill[]): KlineMarker[] {
  const anchors = new Map(bars.filter(bar => admittedBar(run, bar)).map(bar => [Date.parse(bar.time), bar]))
  const markers = new Map<string, KlineMarker>()
  for (const fill of fills) {
    const end = Date.parse(fill.chart_bar_end)
    const at = Date.parse(fill.native_fill_at)
    const bar = anchors.get(end)
    if (!Number.isFinite(at) || at > end || !bar || fill.contract !== bar.physicalContract
      || fill.trading_day !== bar.trading_day) continue
    const opening = fill.side === 'BUY' && fill.position_effect === 'OPEN'
    const closing = fill.side === 'SELL' && (fill.position_effect === 'CLOSE' || fill.position_effect === 'CLOSE_TODAY')
    if ((!opening && !closing) || !fill.native_trade_id || !Number.isFinite(Number(fill.price))
      || Number(fill.price) <= 0 || !Number.isSafeInteger(fill.quantity) || fill.quantity <= 0) continue
    const id = run.runId + ':' + fill.contract + ':' + fill.native_trade_id
    const label = opening ? '回测开仓' : '回测平仓'
    markers.set(id, {
      id, time: bar.time, label,
      tooltip: [newowFillStrategyLabel[run.strategy] + ' · ' + label, beijingTime.format(at),
        fill.contract, fill.price, fill.quantity + ' 手'].join(' · '),
      tone: opening ? 'up' : 'down', position: opening ? 'belowBar' : 'aboveBar', shape: opening ? 'arrowUp' : 'arrowDown',
      fact: {
        layer: 'backtest_fills', frequency: run.frequency, physicalContract: fill.contract,
        sourceIdentity: run.resultDigest, formulaVersion: run.formulaVersion,
      },
    })
  }
  return [...markers.values()]
}
