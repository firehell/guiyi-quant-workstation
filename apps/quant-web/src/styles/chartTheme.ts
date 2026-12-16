export const MARKET_CROSSHAIR_LABEL_BACKGROUND = '#1F2937'

/** Lightweight Charts / ECharts 共用的 K 线配色主题 */
export interface ChartTheme {
  lastPrice: string
  fontFamily: string
  background: string
  grid: string
  axis: string
  text: string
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

/** SSR 或无 CSS 变量时的默认配色（与亮色 tokens.css 对齐） */
const FALLBACK: ChartTheme = {
  lastPrice: '#5e738d',
  fontFamily: "'Inter', 'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif",
  background: '#FFFFFF',
  grid: '#EDF1F7',
  axis: '#98A2B3',
  text: '#33507E',
  textMuted: '#5B718F',
  up: '#DC2626',
  down: '#16A34A',
  candleUp: '#FF403A',
  candleDown: '#22B95D',
  volumeUp: '#FF8383',
  volumeDown: '#80DCA1',
  ema10: '#2563EB',
  ema21: '#F59E0B',
  ema60: '#7C3AED',
  macdDif: '#FF6B2C',
  macdDea: '#365AF5',
  htdy: '#F79009',
  htdyZk1: '#0F766E',
  htdyZd1: '#0891B2',
  htdyZd2: '#D97706',
  rangeIntact: '#2563EB',
  rangeBrokenUp: '#16A34A',
  rangeBrokenDown: '#DC2626',
  rangeFill: 'rgba(37, 99, 235, 0.10)',
  rangeMid: 'rgba(37, 99, 235, 0.65)',
}

function cssValue(style: CSSStyleDeclaration, name: string, fallback: string) {
  return style.getPropertyValue(name).trim() || fallback
}

/** 从 document root 的 CSS 变量解析图表主题（优先 --gy-chart-*） */
export function resolveChartTheme(root: Element = document.documentElement): ChartTheme {
  if (typeof window === 'undefined') return FALLBACK
  const style = window.getComputedStyle(root)
  return {
    lastPrice: cssValue(style, '--gy-chart-last-price', FALLBACK.lastPrice),
    fontFamily: cssValue(style, '--gy-font-sans', FALLBACK.fontFamily),
    background: cssValue(style, '--gy-chart-bg', FALLBACK.background),
    grid: cssValue(style, '--gy-chart-grid', FALLBACK.grid),
    axis: cssValue(style, '--gy-chart-axis', FALLBACK.axis),
    text: cssValue(style, '--gy-chart-text', FALLBACK.text),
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
