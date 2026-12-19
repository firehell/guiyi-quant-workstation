export const MARKET_CROSSHAIR_LABEL_BACKGROUND = '#1F2937'

/** Lightweight Charts / ECharts 共用的 K 线配色主题 */
export interface ChartTheme {
  background: string
  grid: string
  axis: string
  text: string
  lastPrice: string
  fontFamily: string
  textMuted: string
  up: string
  down: string
  candleUp: string
  candleDown: string
  volumeUp: string
  volumeDown: string
  ema10: string
  ema21: string
  ema60: string
  macdDif: string
  macdDea: string
  htdy: string
  htdyZk1: string
  htdyZd1: string
  htdyZd2: string
  rangeIntact: string
  rangeBrokenUp: string
  rangeBrokenDown: string
  rangeFill: string
  rangeMid: string
}

/** SSR 或无 CSS 变量时的默认配色（与 tokens.css 对齐） */
const FALLBACK: ChartTheme = {
  background: '#101822',
  grid: '#24313e',
  axis: '#364451',
  text: '#aabace',
  lastPrice: '#5e738d',
  fontFamily: "'Inter', 'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif",
  textMuted: '#92a4b9',
  up: '#ff707a',
  down: '#57cc91',
  candleUp: '#ef7179',
  candleDown: '#4db7a2',
  volumeUp: '#9e5864',
  volumeDown: '#408679',
  ema10: '#7aa5ff',
  ema21: '#e6b963',
  ema60: '#bc98ef',
  macdDif: '#f8a16d',
  macdDea: '#80a5ff',
  htdy: '#e6ba74',
  htdyZk1: '#60c9b4',
  htdyZd1: '#74cce7',
  htdyZd2: '#ebad62',
  rangeIntact: '#7aa5ff',
  rangeBrokenUp: '#57cc91',
  rangeBrokenDown: '#ff707a',
  rangeFill: 'rgba(122, 165, 255, 0.10)',
  rangeMid: 'rgba(122, 165, 255, 0.65)',
}

function cssValue(style: CSSStyleDeclaration, name: string, fallback: string) {
  return style.getPropertyValue(name).trim() || fallback
}

/** 从 document root 的 CSS 变量解析图表主题（优先 --gy-chart-*） */
export function resolveChartTheme(root: Element = document.documentElement): ChartTheme {
  if (typeof window === 'undefined') return FALLBACK
  const style = window.getComputedStyle(root)
  return {
    background: cssValue(style, '--gy-chart-bg', FALLBACK.background),
    grid: cssValue(style, '--gy-chart-grid', FALLBACK.grid),
    axis: cssValue(style, '--gy-chart-axis', FALLBACK.axis),
    text: cssValue(style, '--gy-chart-text', FALLBACK.text),
    lastPrice: cssValue(style, '--gy-chart-last-price', FALLBACK.lastPrice),
    fontFamily: cssValue(style, '--gy-font-sans', FALLBACK.fontFamily),
    textMuted: cssValue(style, '--gy-text-muted', FALLBACK.textMuted),
    up: cssValue(style, '--gy-up', FALLBACK.up),
    down: cssValue(style, '--gy-down', FALLBACK.down),
    candleUp: cssValue(style, '--gy-chart-candle-up', FALLBACK.candleUp),
    candleDown: cssValue(style, '--gy-chart-candle-down', FALLBACK.candleDown),
    volumeUp: cssValue(style, '--gy-chart-volume-up', FALLBACK.volumeUp),
    volumeDown: cssValue(style, '--gy-chart-volume-down', FALLBACK.volumeDown),
    ema10: cssValue(style, '--gy-chart-ema-10', FALLBACK.ema10),
    ema21: cssValue(style, '--gy-chart-ema', FALLBACK.ema21),
    ema60: cssValue(style, '--gy-chart-ema-60', FALLBACK.ema60),
    macdDif: cssValue(style, '--gy-chart-macd-dif', FALLBACK.macdDif),
    macdDea: cssValue(style, '--gy-chart-macd-dea', FALLBACK.macdDea),
    htdy: cssValue(style, '--gy-status-warning', FALLBACK.htdy),
    htdyZk1: cssValue(style, '--gy-chart-htdy-zk1', FALLBACK.htdyZk1),
    htdyZd1: cssValue(style, '--gy-chart-htdy-zd1', FALLBACK.htdyZd1),
    htdyZd2: cssValue(style, '--gy-chart-htdy-zd2', FALLBACK.htdyZd2),
    rangeIntact: cssValue(style, '--gy-chart-range-intact', FALLBACK.rangeIntact),
    rangeBrokenUp: cssValue(style, '--gy-chart-range-broken-up', FALLBACK.rangeBrokenUp),
    rangeBrokenDown: cssValue(style, '--gy-chart-range-broken-down', FALLBACK.rangeBrokenDown),
    rangeFill: cssValue(style, '--gy-chart-range-fill', FALLBACK.rangeFill),
    rangeMid: cssValue(style, '--gy-chart-range-mid', FALLBACK.rangeMid),
  }
}
