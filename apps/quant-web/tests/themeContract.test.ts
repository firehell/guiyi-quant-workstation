import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, it } from 'node:test'

import { themeOverrides } from '../src/styles/theme.ts'
import { resolveChartTheme } from '../src/styles/chartTheme.ts'

type ThemeRecord = Record<string, any>

function channelToLinear(channel: number) {
  const normalized = channel / 255
  return normalized <= 0.04045
    ? normalized / 12.92
    : ((normalized + 0.055) / 1.055) ** 2.4
}

function luminance(color: string) {
  const match = /^#([0-9a-f]{6})$/i.exec(color)
  assert.ok(match, `expected an opaque six-digit hex color, received ${color}`)
  const value = match[1]
  const channels = [0, 2, 4].map((offset) =>
    channelToLinear(Number.parseInt(value.slice(offset, offset + 2), 16)),
  )
  return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
}

function contrastRatio(foreground: string, background: string) {
  const light = Math.max(luminance(foreground), luminance(background))
  const dark = Math.min(luminance(foreground), luminance(background))
  return (light + 0.05) / (dark + 0.05)
}

describe('theme control contract', () => {
  it('keeps RadioButton active text readable on its selected surface', () => {
    const radio = (themeOverrides as ThemeRecord).Radio
    assert.ok(radio, 'Radio overrides must define the selected control contract')
    assert.notEqual(radio.buttonColorActive, radio.buttonColor)
    assert.notEqual(radio.buttonTextColorActive, radio.textColorDisabled)
    assert.ok(
      contrastRatio(radio.buttonTextColorActive, radio.buttonColorActive) >= 4.5,
      'RadioButton active text must meet WCAG AA contrast',
    )
  })

  it('keeps primary buttons readable in active hover and disabled states', () => {
    const button = (themeOverrides as ThemeRecord).Button
    assert.ok(button.colorPrimary)
    assert.ok(contrastRatio(button.textColorPrimary, button.colorPrimary) >= 4.5)
    assert.ok(contrastRatio(button.textColorHoverPrimary, button.colorHoverPrimary) >= 4.5)
    assert.ok(contrastRatio(button.textColorPressedPrimary, button.colorPressedPrimary) >= 4.5)
    assert.notEqual(button.colorDisabledPrimary, button.colorPrimary)
    assert.notEqual(button.textColorDisabledPrimary, button.textColorPrimary)
  })

  it('uses one explicit selected option contract for Select peers', () => {
    const select = (themeOverrides as ThemeRecord).Select
    const selection = select?.peers?.InternalSelection
    const menu = select?.peers?.InternalSelectMenu
    assert.ok(selection, 'Select must override its InternalSelection peer')
    assert.ok(menu, 'Select must override its InternalSelectMenu peer')
    assert.notEqual(selection.colorActive, selection.color)
    assert.ok(contrastRatio(menu.optionTextColorActive, menu.optionColorActive) >= 4.5)
    assert.notEqual(menu.optionTextColorActive, menu.optionTextColorDisabled)
  })

  it('keeps active tabs distinct from disabled tabs without direction colors', () => {
    const tabs = (themeOverrides as ThemeRecord).Tabs
    assert.notEqual(tabs.tabTextColorActiveLine, tabs.tabTextColorDisabledLine)
    assert.notEqual(tabs.tabTextColorActiveSegment, tabs.tabTextColorDisabledSegment)
    assert.match(tabs.tabTextColorActiveLine, /^#[0-9a-f]{6}$/i)
    assert.match(tabs.tabTextColorActiveSegment, /^#[0-9a-f]{6}$/i)
  })
})

describe('fixed dark theme tokens', () => {
  const css = readFileSync(new URL('../src/styles/tokens.css', import.meta.url), 'utf8')
  function token(name: string): string {
    const value = css.match(new RegExp(`--gy-${name}:\\s*([^;]+);`))?.[1].trim()
    assert.ok(value, `missing --gy-${name}`)
    return value
  }

  it('uses the approved dark surfaces for native and Naive UI controls', () => {
    assert.match(css, /color-scheme:\s*dark/)
    assert.doesNotMatch(css, /color-scheme:\s*light/)
    const common = themeOverrides.common!
    assert.equal(common.bodyColor?.toLowerCase(), token('bg-app'))
    assert.equal(common.cardColor?.toLowerCase(), token('bg-panel'))
    assert.equal(common.popoverColor?.toLowerCase(), token('bg-overlay'))
    assert.equal(common.borderColor?.toLowerCase(), token('border-strong'))
    assert.equal(common.primaryColor?.toLowerCase(), token('accent'))
    assert.equal(common.primaryColorHover?.toLowerCase(), token('accent-hover'))
    assert.equal(common.primaryColorPressed?.toLowerCase(), token('accent-pressed'))
    assert.equal(themeOverrides.Button?.textColorPrimary?.toLowerCase(), token('text-on-accent'))
  })

  it('keeps text, market direction, controls and focus visible on every surface', () => {
    const text = ['text-primary', 'text-secondary', 'text-muted', 'up', 'down']
    for (const background of ['bg-app', 'bg-canvas', 'bg-panel', 'bg-overlay', 'bg-selected']) {
      for (const foreground of text) {
        assert.ok(contrastRatio(token(foreground), token(background)) >= 4.5, `${foreground} on ${background}`)
      }
      for (const foreground of ['border-strong', 'border-focus']) {
        assert.ok(contrastRatio(token(foreground), token(background)) >= 3, `${foreground} on ${background}`)
      }
    }
    assert.equal(token('up'), '#ff707a')
    assert.equal(token('down'), '#57cc91')
  })

  it('keeps chart fallback colors aligned with the dark CSS palette', () => {
    const chart = resolveChartTheme({} as Element)
    for (const [field, name] of [
      ['background', 'chart-bg'], ['text', 'chart-text'], ['grid', 'chart-grid'], ['lastPrice', 'chart-last-price'],
      ['candleUp', 'chart-candle-up'], ['candleDown', 'chart-candle-down'],
      ['volumeUp', 'chart-volume-up'], ['volumeDown', 'chart-volume-down'],
      ['ema10', 'chart-ema-10'], ['ema21', 'chart-ema'], ['ema60', 'chart-ema-60'],
      ['macdDif', 'chart-macd-dif'], ['macdDea', 'chart-macd-dea'],
      ['htdy', 'status-warning'], ['htdyZk1', 'chart-htdy-zk1'], ['htdyZd1', 'chart-htdy-zd1'], ['htdyZd2', 'chart-htdy-zd2'],
    ] as const) {
      assert.equal(chart[field].toLowerCase(), token(name))
    }
    assert.ok(contrastRatio(chart.text, chart.background) >= 4.5)
    assert.ok(contrastRatio('#ffffff', chart.lastPrice) >= 4.5)
    assert.ok(contrastRatio(chart.lastPrice, chart.background) >= 3)
    assert.equal('atr' in chart, false)
  })
})
