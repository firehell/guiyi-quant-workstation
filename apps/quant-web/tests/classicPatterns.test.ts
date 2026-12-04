import assert from 'node:assert/strict'
import test from 'node:test'
import { classicGeometry, type ClassicPatternEvent } from '../src/utils/classicPatterns.ts'
import type { BarData } from '../src/types/market.ts'

test('classic shape uses owner-matched anchors and marks the confirmation at its own bar', () => {
  const bars: BarData[] = [101, 110, 101, 105].map((price, i) => ({
    time: `2026-10-19T0${i}:00:00Z`, trading_day: '2026-10-19', physicalContract: 'RB2701',
    open: price, close: price, high: price + 1, low: price - 1, volume: 100,
  }))
  const points = bars.slice(0, 3).map((bar, index) => ({
    bar_end: bar.time, trading_day: bar.trading_day!, side: index % 2 === 0 ? 'low' as const : 'high' as const,
    price: index % 2 === 0 ? bar.low : bar.high, confirmation_bar_end: bars[3]!.time,
  }))
  const event: ClassicPatternEvent = {
    pattern_id: 'double', kind: 'double_bottom', state: 'CONFIRMED', reason: 'GEOMETRY',
    bar_end: bars[3]!.time, available_at: bars[3]!.time, first_available_at: bars[2]!.time,
    physical_contract: 'RB2701', source: 'canonical', source_revision: 'frozen', points,
    boundaries: [{ role: 'neckline', start: points[1]!, end_price: 111, end_bar: bars[3]!.time,
      end_trading_day: '2026-10-19' }],
  }
  const geometry = classicGeometry(event, [event], bars, '30m', 'guiyi_classic_patterns_v1')
  assert.equal(geometry?.identity?.source, 'frozen')
  assert.equal(geometry?.anchors.at(-1)?.label, '已确认')
  assert.equal(geometry?.anchors.at(-1)?.barEnd, bars[3]!.time)
  assert.equal(geometry?.lines[1]?.points.at(-1)?.price, 111)
  assert.equal(classicGeometry(event, [event], bars.map(bar => ({ ...bar, physicalContract: 'RB2705' })),
    '30m', 'guiyi_classic_patterns_v1'), null)
})
