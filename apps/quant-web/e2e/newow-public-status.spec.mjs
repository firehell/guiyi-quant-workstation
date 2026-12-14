import { expect, test } from '@playwright/test'
import { installNewowProductFixtures, newowRoute, NEWOW_AS_OF } from './newow-product.helpers.mjs'

const contract = 'RB2605'
const segment = 'rb:RB2605:2026-01-01T00:00:00+00:00'
const end = '2026-09-03T07:00:00.000Z'

function decision() {
  const facts = ['trend', 'oscillation'].flatMap(axis => ['week', 'day', 'm60'].map((part, i) => {
    const held = axis === 'trend' || part === 'week'
    return { role: axis + '_' + part, state: held ? 'hold' : 'sell', age: 1,
      frequency: ['1w', '1d', '60m'][i], bar_end: end, physical_contract: contract,
      segment_id: segment, calculation_segment_id: segment, status: 'ready', reason: null,
      source_category: 'canonical_strategy_replay', last_signal: { action_id: axis + '-' + part,
        kind: held ? 'BUILD' : 'CLEAR', bar_end: '2026-09-02T07:00:00Z', price: String(105 + i), calculation_segment_id: segment } }
  }))
  return { cdv2: { formula_version: 'newow_composite_decision_cdv2_1_2_0_v1', as_of: NEWOW_AS_OF,
    executable: false, explanation_only: true, is_probability: false, is_margin_ratio: false,
    total: 78, action: '持有', action_code: 'bullish-bullish', resonance: 'R3', mismatch: null, mismatch_age: -1,
    trend_bias: 'bullish', oscillation_bias: 'bullish', trend_state: { week: 'up', day: 'up', m60: 'up' },
    oscillation_state: { week: 'holding', day: 'cleared', m60: 'cleared' },
    scores: { trend: 30, oscillation: 30, resonance: 14, direction: 12, volatility: -8 },
    deductions: { j_reduce: 0, care: 0, tent: 0 }, cert_extra: 0, certainty_cap: 50, resonance_cap: 60,
    reference_exposure_cap: 50, reference_exposure_range: '20%–50%', volatility_pct: '9.00', volatility_level: 'high',
    extra_sources: {}, missing_roles: [], facts }, prices: null }
}

async function setup(page, missing = false) {
  const cd = decision()
  if (missing) cd.cdv2.facts.forEach(f => Object.assign(f, { status: 'unavailable', state: null, bar_end: null, last_signal: null }))
  await installNewowProductFixtures(page, { weeklyCandidate: true, visualRich: true, transformEnvelope(raw, { section }) {
    if (section === 'explanation') raw.explanation.value.decision_v2 = structuredClone(cd)
  } })
  await page.route('**/api/v1/market/newow/status-observation?**', route => {
    const q = new URL(route.request().url()).searchParams
    if (!q.has('status_at')) return route.fallback()
    if (missing) return route.fulfill({ status: 404, json: { detail: { code: 'MARKET_SESSION_UNAVAILABLE' } } })
    return route.fulfill({ json: { version: 'guiyi_futures_completed_minute_cross_v1', symbol: q.get('symbol'),
      contract: q.get('status_contract'), chartDay: q.get('trading_day'), asOf: q.get('status_at'), tradingDay: q.get('trading_day'),
      phase: 'post', sessionCloseAt: end, buyToday: q.get('status_kind') === 'trend' ? false : null,
      trendLine: '100', baseBarEnd: '2026-09-02T07:00:00Z', price: '101', priceAt: end, reason: null } })
  })
  await page.goto(newowRoute('trend', '1d', '&as_of=' + encodeURIComponent(NEWOW_AS_OF)))
}

test('ordinary product detail switches public level and reference status with the selected strategy', async ({ page }) => {
  await setup(page)
  const level = page.getByTestId('newow-level-card')
  const state = page.getByTestId('newow-public-trade-state')
  await expect(level).toContainText('周线级别上涨')
  await expect(state).toHaveAttribute('data-state', 'S7_HOLD')
  await state.getByRole('button', { name: '说明' }).click()
  await expect(state.getByRole('button', { name: '收起说明' })).toHaveAttribute('aria-expanded', 'true')
  await page.getByRole('tab', { name: '震荡策略', exact: true }).click()
  await expect(level).toContainText('周线级别 · 60分回调')
  await expect(state).toHaveAttribute('data-state', 'OSC_POST_HOLD')
  await expect(state).toContainText('建仓价')
  await expect(state.getByTestId('newow-osc-day-week')).toContainText('日线已清仓、周线未清仓')
  await page.getByLabel('牛哇T策略').click()
  await page.getByLabel('T策略选项').getByRole('button', { name: '主升浪', exact: true }).click()
  await expect(page.getByTestId('newow-product-chart-stage')).toHaveAttribute('data-strategy', 'main_rise')
  await expect(level).toHaveCount(0)
  await expect(state).toHaveCount(0)
})

test('missing authoritative session and indicator facts do not produce a level or a trading action', async ({ page }) => {
  await setup(page, true)
  const state = page.getByTestId('newow-public-trade-state')
  await expect(state).toHaveAttribute('data-state', /S0[ab]/)
  await expect(page.getByTestId('newow-level-card')).toHaveCount(0)
  await expect(state).not.toContainText('建仓 买入')
  await page.getByRole('tab', { name: '震荡策略', exact: true }).click()
  await expect(state).toHaveAttribute('data-state', 'OSC_UNKNOWN')
  await expect(state.getByTestId('newow-osc-day-week')).toHaveCount(0)
})
