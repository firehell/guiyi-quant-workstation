import assert from 'node:assert/strict'
import test from 'node:test'
import { CHART_PROFILES, DISPLAY_CATALOG } from '@guiyi/quant-chart'
import { SubingCrossPrimitive, SUBING_ACTIONS, subingRatioText, subingStrength } from '../src/components/kline/subingCrossPrimitive.ts'
import { SUBING_VOLUME_TIER_COLORS } from '../src/components/kline/subingVolumeTierPrimitive.ts'
import type { SubingChartEvent } from '../src/utils/subingCrossVolume.ts'

function cross(action: SubingChartEvent['action'], sameCount: number, ratio: number | null): SubingChartEvent {
  const golden = action !== 'SHORT' && action !== 'REDUCE_LONG'
  return {
    action, sameCount, time: '2026-03-02T10:30:00+08:00', physicalContract: 'JM2605',
    cross: golden ? 'GOLDEN' : 'DEATH', ema21: 120, dif: golden ? 1 : -1, dea: 0,
    volumeRatio: ratio, volume: ratio ? ratio * 100 : 0, previousVolume: ratio === null ? null : 100,
    volumeTier: ratio === null ? null : ratio >= 3 ? 3 : ratio >= 2 ? 2 : ratio >= 1 ? 1 : 0,
    periods: (['15m', '30m', '60m', '1d'] as const).map((frequency, i) =>
      ({ frequency, direction: i < sameCount ? (golden ? 'UP' : 'DOWN') : 'UNKNOWN', barEnd: null })),
  }
}

function fixture() {
  const primitive = new SubingCrossPrimitive()
  const scale = { barSpacing: 9, offset: 0 }
  const triangles: number[][] = [], fills: string[] = [], labels: string[] = [], borders: number[] = []
  let circles = 0, updates = 0
  let start: number[] = [], segments = 0
  const context = {
    save() {}, restore() {}, beginPath() { segments = 0 }, closePath() { if (segments === 2) triangles.push(start) },
    lineTo() { segments++ }, roundRect() {}, arc() { circles++ }, moveTo(x: number, y: number) { start = [x, y] },
    lineWidth: 0, fillStyle: '', fill() { fills.push(this.fillStyle) }, stroke() { borders.push(this.lineWidth) },
    fillText(text: string) { labels.push(text) }, measureText(text: string) { return { width: text.length * 7 } },
  }
  primitive.attached({
    chart: { timeScale: () => ({ options: () => scale, timeToCoordinate: (time: number) => time + scale.offset }) },
    series: { priceToCoordinate: (price: number) => 300 - price },
    requestUpdate() { updates++ },
  } as any)
  function render() {
    primitive.paneViews()[0]!.renderer()!.draw({
      useMediaCoordinateSpace(fn: any) { fn({ context, mediaSize: { width: 720, height: 300 } }) },
    } as any)
  }
  return { primitive, scale, triangles, fills, labels, borders, render, circles: () => circles, updates: () => updates }
}

test('苏冰量价共振 is a separate opt-in free chart fact', () => {
  const id = 'subing_cross_volume'
  assert.deepEqual(DISPLAY_CATALOG[id], {
    label: '苏冰量价共振', pane: 'main', renderers: ['primitive'],
    source: { type: 'business_fact', owner: 'market.indicators.subing_cross_volume' },
  })
  for (const [profile, settings] of Object.entries(CHART_PROFILES)) {
    assert.equal(settings.allowed.includes(id), profile === 'free')
    assert.equal(settings.mainDefaults.includes(id), false)
  }
})

test('golden below and death above stay on the cross side when the EMA implies a reduction', () => {
  const f = fixture()
  f.primitive.setData([
    { time: 70 as any, price: 130, event: cross('REDUCE_LONG', 4, 3.25) },
    { time: 240 as any, price: 100, event: cross('REDUCE_SHORT', 3, 2.1) },
    { time: 390 as any, price: 125, event: cross('LONG', 2, 1.2) },
    { time: 520 as any, price: 110, event: cross('SHORT', 1, 0.6) },
    { time: 670 as any, price: 120, event: cross('NEUTRAL', 1, null) },
  ], '15m')
  f.render()
  assert.equal(f.circles(), 1)
  assert.deepEqual(f.triangles, [[70, 167], [240, 203], [390, 178], [520, 187], [670, 183]])
  assert.deepEqual(f.labels, ['减多 3.25× · 4/4', '减空 2.10× · 3/4', '多 1.20× · 2/4', '空 0.60×', '中性 —'])
  assert.deepEqual(f.borders, [1, 2, 1.25, 0.65])
  for (const { color } of Object.values(SUBING_ACTIONS)) assert.ok(f.fills.includes(color))
  for (const color of Object.values(SUBING_VOLUME_TIER_COLORS.dark)) assert.ok(f.fills.includes(color))
})

test('at the price extreme labels move beside the arrow and rounded ratios preserve tier boundaries', () => {
  const f = fixture()
  f.primitive.setData([{ time: 640 as any, price: 280, event: cross('SHORT', 2, 1.998) }], '15m')
  f.render()
  assert.deepEqual(f.labels, ['空 <2.00× · 2/4'])
  assert.equal(subingRatioText(0), '0.00×')
  assert.equal(subingRatioText(0.001), '<0.01×')
  assert.equal(subingRatioText(2.999), '<3.00×')
  assert.equal(subingRatioText(3), '3.00×')
})

test('reference counts include the primary exactly once, and compact collisions keep each arrow', () => {
  const event = cross('LONG', 1, 1.2)
  assert.equal(subingStrength(event, '15m'), 0)
  assert.equal(subingStrength(event, '5m'), 1)
  assert.equal(subingStrength(event, '1w'), 1)
  const f = fixture()
  f.scale.barSpacing = 3
  f.primitive.setData([{ time: 40 as any, price: 150, event },
    { time: 50 as any, price: 150, event: cross('LONG', 4, 1.9) }], '15m')
  f.render()
  assert.deepEqual(f.triangles, [[50, 153], [40, 153]])
  assert.deepEqual(f.labels, ['多 1.90×'])
  f.scale.offset = -100
  f.render()
  f.scale.offset = 0
  f.primitive.detached()
  f.render()
  assert.equal(f.updates(), 1)
  assert.equal(f.triangles.length, 2)
})
