import type { calculateMinute } from '@/utils/newowMinuteFormula'

export interface MinutePoint {
  time: string
  price: number
  volume: number
  slot: number
}

type Formula = ReturnType<typeof calculateMinute>
type Ctx = CanvasRenderingContext2D

const rise = '#e74c3c'
const fall = '#27ae60'
const trendColor = '#cc0066'
const font = ' -apple-system, BlinkMacSystemFont, sans-serif'

const palettes = {
  dark: { bg: '#1c1c1e', grid: 'rgba(150,150,150,.25)', text: '#8e8e93', dim: '#8e8e93', line: '#5a5a5c', edge: '#1c1c1e' },
  light: { bg: '#fafafa', grid: '#e8e8e8', text: '#666', dim: '#999', line: '#ccc', edge: '#fff' },
}

const shanghaiClock = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })

export function minuteClock(value: string) {
  if (/[T ]\d\d:\d\d.*(?:Z|[+-]\d{2}:?\d{2})$/i.test(value)) {
    const instant = Date.parse(value)
    if (Number.isFinite(instant)) return shanghaiClock.format(instant)
  }
  const time = /(?:^|T|\s)(\d{1,2}):(\d{2})/.exec(value)
  if (time) return time[1].padStart(2, '0') + ':' + time[2]
  return /^\d{4}$/.test(value) ? value.slice(0, 2) + ':' + value.slice(2) : value
}

export function minuteLayout(points: readonly MinutePoint[], previousClose: number, width: number, start: number, end: number) {
  let high = previousClose
  let low = previousClose
  const indexes: number[] = []
  points.forEach((point, i) => {
    if (point.slot < start || point.slot > end) return
    high = Math.max(high, point.price)
    low = Math.min(low, point.price)
    indexes.push(i)
  })
  const padding = Math.max(high - low, previousClose * 0.02) * 0.15
  const min = Math.min(low - padding, previousClose * 0.98)
  const max = Math.max(high + padding, previousClose * 1.02)
  const left = 48
  const right = Math.max(left + 1, width - 48)
  const step = (right - left) / Math.max(1, end - start)
  const x = (i: number) => left + (points[i].slot - start) * step
  const y = (price: number) => 292 - (price - min) / (max - min || 1) * 284
  return { width, start, end, left, right, step, x, y, indexes, min, max }
}

type Layout = ReturnType<typeof minuteLayout>
interface Scene {
  layout: Layout
  points: readonly MinutePoint[]
  data: Formula
  previousClose: number
  sessionTimes?: readonly string[]
  incomplete?: boolean
  theme: typeof palettes.light
}

function segment(ctx: Ctx, x: number, y: number, x2: number, y2: number) {
  ctx.beginPath()
  ctx.moveTo(x, y)
  ctx.lineTo(x2, y2)
  ctx.stroke()
}

function dot(ctx: Ctx, x: number, y: number, radius: number, edge?: string) {
  ctx.beginPath()
  ctx.arc(x, y, radius, 0, 2 * Math.PI)
  ctx.fill()
  if (edge) {
    ctx.strokeStyle = edge
    ctx.lineWidth = 1
    ctx.stroke()
  }
}

function label(ctx: Ctx, text: string, x: number, y: number, color: string, align: CanvasTextAlign = 'left', size = '10px') {
  ctx.fillStyle = color
  ctx.font = size + font
  ctx.textAlign = align
  ctx.fillText(text, x, y)
}

function grid(ctx: Ctx, scene: Scene, top: number, bottom: number, lines: number) {
  const { left, right } = scene.layout
  ctx.strokeStyle = scene.theme.grid
  ctx.lineWidth = 0.5
  ctx.setLineDash([1, 1])
  for (let i = 0; i < lines; i++) {
    const y = top + (bottom - top) * i / (lines - 1)
    segment(ctx, left, y, right, y)
  }
  for (let i = 1; i < 4; i++) {
    const x = left + (right - left) * i / 4
    segment(ctx, x, top, x, bottom)
  }
  ctx.setLineDash([])
}

// A missing trading slot breaks the trace. Scheduled recesses have adjacent slots.
function chunks(scene: Scene) {
  const sections: number[][] = []
  for (const i of scene.layout.indexes) {
    if (!sections.length || scene.points[i].slot !== scene.points[i - 1]?.slot + 1) sections.push([])
    sections[sections.length - 1].push(i)
  }
  return sections
}

function polyline(ctx: Ctx, section: number[], x: (i: number) => number, y: (i: number) => number, smooth = false) {
  const first = section[0]
  const last = section[section.length - 1]
  ctx.beginPath()
  ctx.moveTo(x(first), y(first))
  for (let j = 1; j < section.length - 1; j++) {
    const i = section[j]
    const next = section[j + 1]
    if (smooth) ctx.quadraticCurveTo(x(i), y(i), (x(i) + x(next)) / 2, (y(i) + y(next)) / 2)
    else ctx.lineTo(x(i), y(i))
  }
  ctx.lineTo(x(last), y(last))
}

function drawPrice(ctx: Ctx, scene: Scene) {
  const { layout, data, previousClose, theme, points, sessionTimes } = scene
  const { left, right, indexes, x, y } = layout
  const sections = chunks(scene)
  grid(ctx, scene, 8, 292, 5)
  for (let i = 0; i < 5; i++) {
    const price = layout.max - i * (layout.max - layout.min) / 4
    const pct = 100 * (price - previousClose) / previousClose
    label(ctx, price.toFixed(2), left - 4, y(price) + 4, theme.text, 'right')
    label(ctx, (pct >= 0 ? '+' : '') + pct.toFixed(2) + '%', right + 4, y(price) + 4, pct >= 0 ? '#ff3b30' : '#34c759')
  }
  const line = (data.prices[indexes[indexes.length - 1]] ?? previousClose) >= previousClose ? rise : fall
  ctx.save()
  const gradient = ctx.createLinearGradient(0, 8, 0, 292)
  gradient.addColorStop(0, line + '26')
  gradient.addColorStop(0.7, line + '08')
  gradient.addColorStop(1, line + '00')
  for (const part of sections) {
    polyline(ctx, part, x, i => y(data.prices[i]))
    ctx.lineTo(x(part[part.length - 1]), 292)
    ctx.lineTo(x(part[0]), 292)
    ctx.closePath()
    ctx.fillStyle = gradient
    ctx.fill()
  }
  ctx.strokeStyle = theme.line
  ctx.lineWidth = 0.8
  ctx.setLineDash([3, 3])
  segment(ctx, left, y(previousClose), right, y(previousClose))
  ctx.setLineDash([])
  if (points.length && !scene.incomplete) {
    const last = data.prices[data.prices.length - 1]
    const high = Math.max(...data.prices)
    const low = Math.min(...data.prices)
    const largerUpside = high - previousClose > previousClose - low
    if (last !== previousClose && (last !== high || !largerUpside) && (last !== low || largerUpside)) {
      ctx.strokeStyle = 'rgba(142,142,147,0.5)'
      ctx.setLineDash([2, 3])
      segment(ctx, left, y(last), right, y(last))
      ctx.setLineDash([])
    }
  }
  const bands = [
    [data.var1, 'rgba(52,199,89,.7)', 1.6],
    [data.var2, 'rgba(255,45,85,.7)', 1.6],
    [data.hhv33, 'rgba(52,199,89,.55)', 1.5],
    [data.llv33, 'rgba(255,59,48,.55)', 1.5],
  ] as const
  for (const [values, color, radius] of bands) {
    ctx.fillStyle = color
    for (const i of indexes) {
      if (Number.isFinite(values[i])) dot(ctx, x(i), y(values[i]), radius)
    }
  }
  if (indexes[0] === 0 && data.var6Arr.length) {
    const first = data.prices[0]
    ctx.fillStyle = first > previousClose ? '#ff2d55' : first < previousClose ? '#5ac8e6' : '#966f33'
    dot(ctx, x(0), y(first), 2.2)
  }
  for (const part of sections) {
    if (data.averagePrices.length) {
      ctx.strokeStyle = '#ff9900'
      ctx.lineWidth = 1
      polyline(ctx, part, x, i => y(data.averagePrices[i]))
      ctx.stroke()
    }
    ctx.strokeStyle = line
    ctx.lineWidth = 1.3
    ctx.lineJoin = ctx.lineCap = 'round'
    polyline(ctx, part, x, i => y(data.prices[i]), true)
    ctx.stroke()
    if (part.length === 1) {
      ctx.fillStyle = line
      dot(ctx, x(part[0]), y(data.prices[part[0]]), 1.5)
    }
  }
  const lastIndex = indexes[indexes.length - 1]
  if (lastIndex !== undefined) {
    ctx.fillStyle = line
    dot(ctx, x(lastIndex), y(data.prices[lastIndex]), 3, theme.edge)
  }
  for (const marker of data.signals) {
    const px = x(marker.index)
    if (px < left || px > right) continue
    const py = y(marker.price)
    const buy = marker.type === 'buy'
    const direction = buy ? -1 : 1
    const color = buy ? rise : fall
    ctx.fillStyle = color
    dot(ctx, px, py, 4.5, theme.edge)
    ctx.beginPath()
    ctx.moveTo(px, py + direction * 10)
    ctx.lineTo(px - 4, py + direction * 4)
    ctx.lineTo(px + 4, py + direction * 4)
    ctx.closePath()
    ctx.fill()
    label(ctx, buy ? 'B' : 'S', px, py + (buy ? 15 : -12), color, 'center', 'bold 9px')
    label(ctx, marker.price.toFixed(2), px, py + direction * 14, color, 'center', 'bold 9px')
  }
  ctx.restore()
  const count = Math.max(2, Math.min(6, Math.floor((right - left) / 55)))
  if (sessionTimes?.length) {
    const slotX = (slot: number) => left + (slot - layout.start) * layout.step
    // Wall-clock discontinuities in the exchange calendar identify actual recesses.
    for (let slot = Math.max(1, layout.start); slot <= layout.end && slot < sessionTimes.length; slot++) {
      const before = Date.parse(sessionTimes[slot - 1])
      const now = Date.parse(sessionTimes[slot])
      if (Number.isFinite(now) && Number.isFinite(before) && now - before > 60_000) {
        ctx.strokeStyle = theme.line
        ctx.setLineDash([3, 3])
        segment(ctx, slotX(slot), 8, slotX(slot), 292)
        ctx.setLineDash([])
      }
    }
    let lastX = -Infinity
    for (let j = 0; j < count; j++) {
      const slot = Math.round(layout.start + j * (layout.end - layout.start) / (count - 1))
      const time = sessionTimes[slot]
      if (time && slotX(slot) - lastX >= 38) {
        label(ctx, minuteClock(time), slotX(slot), 311, theme.dim, 'center')
        lastX = slotX(slot)
      }
    }
    return
  }
  const first = indexes[0]
  if (first === undefined) return
  let previousLabel = -Infinity
  for (let t = 0; t < count; t++) {
    const target = x(first) + t * (x(lastIndex) - x(first)) / (count - 1)
    const i = indexes.reduce((nearest, current) => Math.abs(x(current) - target) < Math.abs(x(nearest) - target) ? current : nearest, first)
    if (x(i) - previousLabel < 38) continue
    label(ctx, minuteClock(points[i].time), x(i), 311, theme.dim, 'center')
    previousLabel = x(i)
  }
}

function drawVolume(ctx: Ctx, scene: Scene) {
  const { data, layout, previousClose, theme } = scene
  const { x, indexes, step } = layout
  const max = Math.max(1, ...indexes.map(i => data.volumes[i]))
  const maxAverage = Math.max(1, ...data.volumeMa5)
  const width = Math.max(1.2, step * 0.7)
  const barX = (i: number) => x(i) + step * 0.15
  for (const i of indexes) {
    const height = 60 * data.volumes[i] / max
    ctx.fillStyle = data.prices[i] >= (i ? data.prices[i - 1] : previousClose) ? 'rgba(231,76,60,.7)' : 'rgba(39,174,96,.7)'
    const prevSlot = i > 0 ? scene.points[i - 1].slot : -1
    if (scene.incomplete && scene.points[i].slot !== prevSlot + 1) ctx.fillStyle = theme.dim
    ctx.fillRect(barX(i), 68 - height, width, Math.max(0.5, height))
  }
  ctx.strokeStyle = '#f5a623'
  ctx.lineWidth = 0.8
  for (const part of data.volumeMa5.length ? chunks(scene) : []) {
    polyline(ctx, part, i => barX(i) + width / 2, i => 68 - data.volumeMa5[i] / maxAverage * 60)
    ctx.stroke()
  }
  label(ctx, (scene.incomplete ? '已见 VOL: ' : 'VOL: ') + data.volumes.reduce((sum, v) => sum + v, 0).toFixed(0), 4, 12, theme.dim)
}

function drawTrend(ctx: Ctx, scene: Scene) {
  const { layout, data, theme } = scene
  const { x, left, right } = layout
  const { trendLine, bb0, aa, dd0, cc } = data.newow1
  const y = (value: number) => 102 - value * 0.94
  grid(ctx, scene, 8, 102, 4)
  for (const [value, color] of [[89, fall], [11, rise], [50, theme.line]] as const) {
    ctx.strokeStyle = color
    ctx.lineWidth = 0.8
    ctx.setLineDash([2, 3])
    segment(ctx, left, y(value), right, y(value))
    if (value !== 50) label(ctx, String(value), right + 2, y(value) + 3, color, 'left', '9px')
  }
  ctx.setLineDash([])
  ctx.strokeStyle = trendColor
  ctx.lineWidth = 1.3
  for (const part of trendLine.length ? chunks(scene) : []) {
    polyline(ctx, part, x, i => y(trendLine[i]))
    ctx.stroke()
  }
  const last = trendLine.length - 1
  if (last >= 0) {
    const arrow = trendLine[last] >= (trendLine[last - 1] ?? trendLine[last]) ? '↑' : '↓'
    label(ctx, 'NEWOW1 趋势线:' + trendLine[last].toFixed(2) + arrow, left + 4, 20, trendColor, 'left', 'bold 10px')
  }
  const previousLabel = { buy: -999, sell: -999 }
  // Off-screen candidates consume the same 45px spacing as on the source page.
  for (let i = 0; i < trendLine.length; i++) {
    if (scene.points[i].slot > layout.end) break
    const signals = [
      [bb0[i], 'buy', '买', 20, rise, true], [aa[i], 'buy', '抄底买入', 5, '#f5a623', false],
      [dd0[i], 'sell', '卖', 80, fall, true], [cc[i], 'sell', '逃顶卖出', 95, theme.text, false],
    ] as const
    for (const [active, side, text, level, color, mark] of signals) {
      if (!active || x(i) - previousLabel[side] <= 45) continue
      previousLabel[side] = x(i)
      if (scene.points[i].slot < layout.start) continue
      label(ctx, text, x(i) + 4, y(level), color, 'left', 'bold 9px')
      if (mark) dot(ctx, x(i), y(level) - 4, 3, '#fff')
    }
  }
  label(ctx, 'DLC', left, 126, theme.dim)
  label(ctx, 'NEWOW1 趋势线', (right + left) / 2, 126, theme.dim, 'center')
  label(ctx, 'TOB', right, 126, theme.dim, 'right')
}

const forceColors = ['rgba(255,59,48,.65)', 'rgba(52,199,89,.6)', 'rgba(0,122,255,.9)', 'rgba(255,204,0,.9)']
const forceLabels = ['进场', '洗盘', '拉高', '出货']

function drawForce(ctx: Ctx, scene: Scene) {
  const { mainForce: mf } = scene.data
  const { left, right, step, indexes, x } = scene.layout
  const top = 28
  const bottom = 102
  const zero = top + 0.8 * (bottom - top)
  grid(ctx, scene, top, bottom, 4)
  ctx.setLineDash([4, 3])
  ctx.strokeStyle = scene.theme.line
  ctx.lineWidth = 1
  segment(ctx, left, zero, right, zero)
  ctx.setLineDash([])
  const upperWidth = Math.max(1, step * 0.9)
  const lowerWidth = Math.max(2, step * 0.8)
  for (const i of indexes) {
    if (mf.entry[i] || mf.wash[i]) {
      const height = mf.var5f[i] / mf.upperMax * (zero - top)
      ctx.fillStyle = forceColors[mf.entry[i] ? 0 : 1]
      if (height >= 0.5) ctx.fillRect(x(i) - upperWidth / 2, zero - height, upperWidth, Math.max(3, height))
    }
    if (mf.lift[i] || mf.distribute[i]) {
      const scale = mf.lift[i] ? 4 : 3
      const height = Math.abs(mf.var51[i]) / mf.lowerMax * (bottom - zero) * scale
      ctx.fillStyle = forceColors[mf.lift[i] ? 2 : 3]
      ctx.fillRect(x(i) - lowerWidth / 2, zero, lowerWidth, Math.min(bottom - zero, Math.max(4, height)))
    }
  }
  const i = mf.var5f.length - 1
  if (i < 0) return
  const upper = mf.var5f[i]
  const lower = mf.var51[i]
  const prevUpper = mf.var5f[i - 1] ?? 0
  const prevLower = mf.var51[i - 1] ?? 0
  const readings = [
    (upper > prevUpper ? upper : 0).toFixed(2),
    (upper < prevUpper ? upper : 0).toFixed(2) + (upper >= prevUpper ? '↓' : '↑'),
    (lower > prevLower ? lower : 0).toFixed(2) + (lower < prevLower ? '↑' : '↓'),
    (lower < prevLower ? lower : 0).toFixed(2) + (lower > prevLower ? '↓' : '↑'),
  ]
  const spacing = Math.min(80, (scene.layout.width - 10) / 4)
  const begin = Math.max(3, Math.min(left, scene.layout.width - 4 * spacing))
  forceLabels.forEach((name, j) => {
    const px = begin + spacing * j
    label(ctx, name + ':' + readings[j], px, 16, ['#ff3b30', '#34c759', '#007aff', '#c99e00'][j], 'left', '9px')
    ctx.fillStyle = forceColors[j]
    ctx.fillRect(px, 26, 8, 8)
    label(ctx, name, px + 10, 34, scene.theme.text, 'left', '9px')
  })
}

export function paintMinuteChart(canvases: readonly HTMLCanvasElement[], layout: Layout, points: readonly MinutePoint[], data: Formula, previousClose: number, dark: boolean, sessionTimes?: readonly string[], incomplete = false) {
  const theme = palettes[dark ? 'dark' : 'light']
  const scene = { layout, points, data, previousClose, sessionTimes, incomplete, theme }
  const dpr = window.devicePixelRatio || 1
  const painters = [drawPrice, drawVolume, drawTrend, drawForce]
  canvases.forEach((canvas, i) => {
    const height = [320, 80, 130, 130][i]
    const width = Math.round(layout.width * dpr)
    if (canvas.width !== width || canvas.height !== Math.round(height * dpr)) {
      canvas.width = width
      canvas.height = Math.round(height * dpr)
    }
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    ctx.save()
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.fillStyle = theme.bg
    ctx.fillRect(0, 0, layout.width, height)
    painters[i](ctx, scene)
    ctx.restore()
  })
}
