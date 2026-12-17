import { expect, test } from '@playwright/test'

test('retains archived chart and review labels without offering new writes', async ({ page }) => {
  const id = '0123456789abcdef0123456789abcdef'
  const bars = Array.from({ length: 6 }, (_, i) => ({ i, o: '100', h: '103', l: '99', c: '101', v: '92', oi: '1100' }))
  const prefixes = Array.from({ length: 6 }, (_, i) => ({
    case_id: `W0${i + 1}`, bars, daily: bars, tick: '1', atr: '2', current: '101', pivots: [], observations: [],
    risk_distance: { LONG: '10', SHORT: '10' }, reward_distance: { LONG: '20', SHORT: '20' },
  }))
  const sheets = Object.fromEntries(['A', 'B'].map(who => [who, prefixes.map(p => ({
    case_id: p.case_id, direction: 'LONG', take: false, reason: who + ' 的独立判断',
  }))]))
  const at = '2025-02-03T15:00:00+08:00'
  let revealed = false
  const summary = () => ({
    study_id: id, case_count: 6, locked_reviewers: Object.keys(sheets), created_at: at,
    status: revealed ? 'REVEALED' : sheets.A && sheets.B ? 'READY_TO_REVEAL' : 'OPEN',
  })
  const detail = () => ({
    ...summary(), prefix_digest: 'f'.repeat(64), prefixes, protocol: { version: 'luyao_blind_close_30m_v2', archive_scope: '核对回测库覆盖', judgment: '先锁定判断', score: '后验方向', criteria: revealed ? '双组复验' : undefined, risk: '2R' },
    labels: revealed ? sheets : null,
    result: !revealed ? null : { cases: prefixes.map(p => ({
      case_id: p.case_id, cohort: 'discovery', contract: 'TEST_CONTRACT', product: 'test', cutoff: at,
      through: '2025-02-06', status: p.case_id === 'W02' ? 'ROLLOVER_INTERRUPTED' : 'SCORED',
      outcome_direction: p.case_id === 'W02' ? undefined : 'LONG', first_close: '101', last_close: '104', high: '107', low: '100', delta: '3',
      future_bars: bars.map((b, i) => ({ ...b, at: new Date(Date.parse(at) + (i + 1) * 1800000).toISOString() })),
      by_reviewer: p.case_id === 'W02' ? {} : { A: { direction_correct: false, anchor_touched: null, pressure_touched: null }, B: { direction_correct: true, anchor_touched: null, pressure_touched: null } },
    })), groups: {}, conclusions: ['测试组验证结论'] },
  })
  await page.route('**/api/v1/backtests/luyao-blind**', async route => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (path.endsWith('/luyao-blind')) return route.fulfill({ json: { items: [summary()], total: 1 } })
    expect(req.method()).toBe('GET')
    return route.fulfill({ json: detail() })
  })
  await page.goto('/backtests?view=luyao-blind')
  await page.getByRole('link', { name: id }).click()
  const section = page.getByRole('region', { name: '路遥策略盲标回放' })
  await expect(section.getByRole('img', { name: '截断前匿名 K 线' })).toBeVisible()
  await expect(section.getByRole('img', { name: '揭盲后 K 线' })).toHaveCount(0)
  await expect(section.getByRole('button', { name: /锁定|揭示|创建/ })).toHaveCount(0)
  revealed = true
  await page.reload()
  await expect(section.getByRole('img', { name: '揭盲后 K 线' })).toBeVisible()
  await expect(section.getByText('A 的独立判断')).toBeVisible()
  await expect(section.getByText('B 的独立判断')).toBeVisible()
  await expect(section.getByText('测试组验证结论')).toBeVisible()
  await expect(section.getByText('验证期方向', { exact: true })).toBeVisible()
  await section.getByLabel('回放窗口').selectOption('W02')
  await expect(section.getByText(/主力换月，缺少同一主力合约的连续验证行情/)).toBeVisible()
  await expect(section.getByRole('img', { name: '揭盲后 K 线' })).toHaveCount(0)
  await expect(section.getByText('验证期方向', { exact: true })).toHaveCount(0)
  await expect(section.getByText('方向未计分 · 锚定线未计分 · 阻挡位未计分', { exact: true })).toHaveCount(2)
})
