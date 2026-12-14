import { expect, test } from '@playwright/test'

test('keeps two review sheets isolated and shows the forward chart only after reveal', async ({ page }) => {
  const id = '0123456789abcdef0123456789abcdef'
  const bars = Array.from({ length: 6 }, (_, i) => ({ i, o: '100', h: '103', l: '99', c: '101', v: '92', oi: '1100' }))
  const prefixes = Array.from({ length: 6 }, (_, i) => ({
    case_id: `W0${i + 1}`, bars, daily: bars, tick: '1', atr: '2', current: '101', pivots: [], observations: [],
    risk_distance: { LONG: '10', SHORT: '10' }, reward_distance: { LONG: '20', SHORT: '20' },
  }))
  const sheets = {}
  const at = '2025-02-03T15:00:00+08:00'
  let revealed = false
  let revealCalls = 0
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
    if (req.method() === 'POST' && path.includes('/labels/')) {
      const body = req.postDataJSON()
      expect(body.prefix_digest).toBe('f'.repeat(64))
      expect(body.labels).toHaveLength(6)
      sheets[path.split('/').at(-1)] = body.labels
    }
    if (path.endsWith('/reveal')) {
      expect(Object.keys(sheets).sort()).toEqual(['A', 'B'])
      revealCalls++
      revealed = true
    }
    return route.fulfill({ json: detail() })
  })
  await page.goto('/backtests?view=luyao-blind')
  await page.getByRole('link', { name: id }).click()
  const section = page.getByRole('region', { name: '路遥策略盲标回放' })
  await expect(section.getByRole('img', { name: '截断前匿名 K 线' })).toBeVisible()
  for (const who of ['A', 'B']) {
    await expect(section.getByRole('button', { name: '揭示后续走势' })).toHaveCount(0)
    await expect(section.getByText('TEST_CONTRACT')).toHaveCount(0)
    await section.getByLabel('独立评审').selectOption(who)
    await expect(section.getByLabel('独立评审')).toHaveValue(who)
    const lock = section.getByRole('button', { name: `锁定评审 ${who} 的全部判断` })
    await expect(lock).toBeDisabled()
    for (const p of prefixes) {
      await section.getByLabel('回放窗口').selectOption(p.case_id)
      await section.getByRole('combobox', { name: '方向', exact: true }).selectOption(who === 'A' ? 'SHORT' : 'LONG')
      await section.getByRole('combobox', { name: '做不做', exact: true }).selectOption('NO')
      await section.getByLabel('判断理由').fill(`${who} 的独立判断`)
    }
    await lock.click()
    await expect(section.getByText(new RegExp('已锁评审 ' + (who === 'A' ? 'A' : 'A、B')))).toBeVisible()
    await expect(section.getByText('A 的独立判断')).toHaveCount(0)
  }
  await expect(section.getByRole('img', { name: '揭盲后 K 线' })).toHaveCount(0)
  expect(revealCalls).toBe(0)
  await section.getByRole('button', { name: '揭示后续走势' }).click()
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
  expect(revealCalls).toBe(1)
})

test('retries creation of the same registered windows using the same request key', async ({ page }) => {
  const id = 'abcdef0123456789abcdef0123456789'
  let first
  await page.route('**/api/v1/backtests/luyao-blind**', async route => {
    const req = route.request()
    if (req.method() !== 'POST') return route.fulfill({ json: { items: [], prefixes: [], total: 0 } })
    const body = req.postDataJSON()
    if (!first) {
      first = body
      expect(body.windows.map(w => w.cohort)).toEqual(['discovery', 'discovery', 'discovery', 'replication', 'replication', 'replication'])
      expect(body.windows.every(w => w.cutoff === '2025-02-07T15:00:00+08:00')).toBe(true)
      return route.abort('failed')
    }
    expect(body).toEqual(first)
    return route.fulfill({ status: 201, json: { study_id: id } })
  })
  await page.goto('/backtests?view=luyao-blind')
  await page.getByText('新建盲标批次', { exact: true }).click()
  const form = page.getByRole('group', { name: '研究窗口（北京时间）' })
  const products = ['AA', 'BB', 'CC', 'DD', 'EE', 'FF']
  for (const [i, product] of products.entries()) {
    await form.getByRole('textbox', { name: '品种' }).nth(i).fill(product)
    await form.getByLabel('前缀开始交易日').nth(i).fill('2025-01-06')
    await form.getByLabel('截断交易日').nth(i).fill('2025-02-07')
    await form.getByLabel('揭盲结束交易日').nth(i).fill('2025-02-14')
  }
  const submit = form.getByRole('button', { name: '保存批次与盲标前缀' })
  await submit.click()
  await expect(page.getByRole('alert')).toContainText('用原窗口重试')
  await submit.click()
  await expect(page).toHaveURL(new RegExp('study=' + id))
})

test('management locks the current observation before displaying a newly visible bar', async ({ page }) => {
  const id = '77777777777777777777777777777777'
  const bars = [{ i: 0, o: '101', h: '104', l: '100', c: '103', v: '123', oi: '150000' }]
  let step = 0
  const study = () => ({
    study_id: id, case_count: 1, locked_reviewers: ['A', 'B'], created_at: '2025-01-03T15:00:00+08:00',
    status: 'MANAGING', labels: null, result: null, prefix_digest: 'd'.repeat(64),
    protocol: { version: 'test', review_mode: 'ENTRY_MANAGEMENT' },
    prefixes: [{ case_id: 'W01', bars, daily: bars, current: '103', atr: '3', tick: '1', observations: [], pivots: [],
      risk_distance: { LONG: '5', SHORT: '5' }, reward_distance: { LONG: '10', SHORT: '10' } }],
    management: { W01: { direction: 'LONG', reference_price: '103', step, active: ['A', 'B'], complete: false, locked: step ? [] : ['A'],
      visible_bars: step ? [{ ...bars[0], c: '108' }] : [], decisions: null } },
  })
  await page.route('**/api/v1/backtests/luyao-blind**', async route => {
    const req = route.request()
    if (req.method() === 'GET' && req.url().endsWith('/management/W01/B')) {
      return route.fulfill({ json: { reviewer: 'B', decisions: [], protected: false } })
    }
    if (req.method() === 'POST') {
      expect(req.url()).toMatch(/management\/W01\/B$/)
      expect(req.postDataJSON()).toEqual({ step: 0, action: 'HOLD', reason: '当前区间仍完整' })
      step = 1
    }
    return route.fulfill({ json: new URL(req.url()).pathname.endsWith('/luyao-blind') ? { items: [study()], total: 1 } : study() })
  })
  await page.goto('/backtests?view=luyao-blind&study=' + id)
  const section = page.getByRole('region', { name: '逐根持仓复核' })
  await expect(section).toContainText('已观察 0 根')
  await expect(section).not.toContainText('108')
  await section.getByLabel('持仓评审').selectOption('B')
  await section.getByLabel('当前动作').selectOption('HOLD')
  await section.getByLabel('动作依据').fill('当前区间仍完整')
  await section.getByRole('button', { name: '锁定本步观察' }).click()
  await expect(section).toContainText('已观察 1 根')
  await expect(section).toContainText('收 108')
  await expect(page.getByRole('heading', { name: '揭盲后走势' })).toHaveCount(0)
})
