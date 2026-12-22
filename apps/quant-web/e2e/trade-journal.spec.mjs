import { expect, test } from '@playwright/test'

test('plan revision, four-fill case, week review and no-trade day survive reload', async ({ page, baseURL }) => {
  test.skip(process.env.GUIYI_TRADE_JOURNAL_E2E !== '1', 'Requires the isolated trade journal API and test database.')
  expect(baseURL).toBe('http://127.0.0.1:5191')
  await page.route('**/api/**', route => {
    const request = route.request()
    const { origin, pathname } = new URL(request.url())
    if (origin !== baseURL || !['GET', 'PUT'].includes(request.method()) ||
      (request.method() === 'PUT' && !pathname.startsWith('/api/v1/trade-journal/'))) return route.abort()
    return route.continue()
  })
  const title = '回抽案例 ' + Date.now()
  const consoleErrors = []
  const replayCuts = []
  await page.route('**/api/v1/market/bars/page?**', async route => {
    const query = new URL(route.request().url()).searchParams
    if (query.get('contract') !== 'RB2701') return route.continue()
    const before = query.get('before')
    replayCuts.push([before, query.get('inclusive_before'), query.get('frequency'), query.get('series_kind')])
    const bars = Array.from({ length: 8 }, (_, index) => ({
      bar_end: new Date(Date.UTC(2026, 10, 27, 13, 6 + index)).toISOString(), trading_day: '2026-11-30',
      open: 3100 + index, high: 3102 + index, low: 3099 + index, close: 3101 + index,
      volume: 8, turnover: null, open_interest: null,
    })).filter(bar => bar.bar_end <= before)
    await route.fulfill({ json: { request: Object.fromEntries(query), bars } })
  })
  page.on('pageerror', error => consoleErrors.push(error.message))
  const account = process.env.GUIYI_TRADE_JOURNAL_TEST_ACCOUNT ?? 'journal-e2e'
  const journalRead = page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/v1/trade-journal' && response.request().method() === 'GET')
  await page.goto('/trade-journal?' + new URLSearchParams({ day: '2026-11-30', source: 'SIMNOW', scope: account }))
  await expect(page.getByRole('heading', { name: '交易复盘', exact: true })).toBeVisible()
  const response = await journalRead
  expect(response.ok()).toBe(true)
  const query = new URL(response.url()).searchParams
  expect(query.get('source')).toBe('SIMNOW')
  expect(query.get('scope')).toBe(account)
  const { component_version } = await response.json()
  expect(component_version).toMatch(/^\d+\.\d+\.\d+$/)
  await expect(page.getByText('v' + component_version, { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '交易案例', exact: true }).click()
  await page.getByRole('button', { name: '交易计划', exact: true }).click()
  await page.getByRole('button', { name: '新建计划', exact: true }).click()
  await page.getByLabel('计划标题').fill(title + '计划')
  await page.getByLabel('品种', { exact: true }).first().fill('RB')
  await page.getByLabel('入场条件', { exact: true }).fill('首次计划等回抽')
  await page.getByRole('button', { name: '保存计划' }).click()
  await expect(page.getByText('计划已保存')).toBeVisible()

  const plan = page.locator('article').filter({ has: page.getByRole('heading', { name: title + '计划' }) })
  await plan.getByRole('button', { name: '从计划建案例' }).click()
  await page.getByLabel('案例标题').fill(title)
  await page.getByLabel('物理合约').fill('RB2701')
  await page.getByRole('button', { name: '建立案例' }).click()
  await expect(page.getByRole('heading', { name: '行情回放', exact: true })).toBeVisible()
  const casePath = page.url()

  await page.getByRole('button', { name: '成交记录', exact: true }).click()
  await page.getByRole('button', { name: '添加人工记录' }).click()
  await page.getByLabel('发生时间（北京时间）').fill('2026-11-27T21:01')
  await page.getByLabel('备注', { exact: true }).fill('夜盘观察，等待回抽确认')
  await page.getByRole('button', { name: '添加到时间线' }).click()
  await expect(page.getByText('时间线已更新')).toBeVisible()

  await page.getByRole('button', { name: '查询证据' }).click()
  await page.getByRole('button', { name: account, exact: true }).click()
  // Source fixtures belong to the dedicated test account on the isolated PostgreSQL instance.
  for (const id of ['journal-open', 'journal-add', 'journal-reduce', 'journal-close']) {
    await page.getByRole('checkbox', { name: new RegExp(id) }).check()
  }
  await page.getByRole('button', { name: '关联选中证据' }).click()
  await expect(page.getByText('来源证据已关联')).toBeVisible()
  await page.getByRole('button', { name: '执行时间线', exact: true }).click()
  await expect(page.locator('.timeline li')).toHaveCount(5)
  await expect(page.locator('.timeline li').nth(1)).toContainText('成交价 3100')
  await expect(page.locator('.timeline li').nth(4)).toContainText('成交价 3110')

  await page.getByRole('button', { name: '行情回放', exact: true }).click()
  await page.getByRole('button', { name: '开仓时', exact: true }).click()
  await expect(page.getByText('成交价 3110', { exact: false })).toHaveCount(0)
  await expect(page.getByText('关联成交净额', { exact: false })).toHaveCount(0)
  const chart = page.getByRole('img', { name: 'RB2701 分钟成交回放' })
  await expect(chart.locator('canvas').first()).toBeVisible()
  expect(await chart.evaluate(node => node.getBoundingClientRect().height)).toBeGreaterThan(200)
  expect(replayCuts).toContainEqual(['2026-11-27T13:10:00.000Z', 'true', '1m', 'contract'])
  await page.setViewportSize({ width: 390, height: 820 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.setViewportSize({ width: 1440, height: 900 })

  await page.getByRole('button', { name: '五维复盘', exact: true }).click()
  const entry = page.getByRole('group', { name: '入场质量' })
  await entry.getByLabel('自评').selectOption('MISSED')
  await entry.getByLabel('标签').fill('提前入场')
  await entry.getByLabel('观察与反思').fill('进场早于回抽完成')
  await page.getByLabel('标记为已结案').check()
  await page.getByLabel('下次可执行的改进').fill('等待回抽确认')
  await page.getByRole('button', { name: '保存案例复盘' }).click()
  await expect(page.getByText('案例复盘已保存')).toBeVisible()
  const incomplete = await page.request.get('/api/v1/trade-journal/unreviewed?source=SIMNOW&day=2026-11-30')
  expect(incomplete.ok()).toBe(true)
  expect((await incomplete.json()).items).toContainEqual(expect.objectContaining({ title, reviewed: false, closed: true }))
  await page.getByRole('link', { name: '摘录到经验库' }).click()
  await page.getByLabel('标题', { exact: true }).fill(title + '复盘经验')
  await page.getByLabel('复盘经验').fill('等到回抽确认再进场')
  await page.getByRole('button', { name: '保存经验' }).click()
  await expect(page.getByRole('heading', { name: title + '复盘经验' })).toBeVisible()
  await page.locator('article').filter({ hasText: title + '复盘经验' }).getByRole('link', { name: '查看来源案例' }).click()
  await page.getByRole('button', { name: '交易计划', exact: true }).click()

  await plan.getByRole('button', { name: '查看或编辑' }).click()
  await page.getByLabel('入场条件', { exact: true }).fill('计划后续修订')
  await page.getByRole('button', { name: '保存计划' }).click()
  await expect(plan.getByText('计划后续修订')).toBeVisible()
  await page.goto(casePath)
  await page.getByRole('button', { name: '事前计划', exact: true }).click()
  await expect(page.getByText('首次计划等回抽')).toBeVisible()
  await page.getByRole('button', { name: '执行时间线', exact: true }).click()
  await expect(page.locator('.timeline li')).toHaveCount(5)
  await page.getByRole('button', { name: '五维复盘', exact: true }).click()
  await expect(entry.getByLabel('标签')).toHaveValue('提前入场')

  await page.getByRole('link', { name: '← 交易复盘' }).click()
  await page.getByRole('button', { name: '交易案例', exact: true }).click()
  await page.getByRole('button', { name: '交易周', exact: true }).click()
  await page.getByLabel('标签', { exact: true }).fill('提前入场')
  await page.getByRole('button', { name: '筛选', exact: true }).click()
  await expect(page.getByRole('link', { name: title, exact: true })).toBeVisible()
  await page.getByRole('button', { name: '复盘总结', exact: true }).click()
  await page.getByRole('checkbox', { name: title, exact: true }).check()
  await page.getByLabel('执行偏差与反复问题').fill('复盘提前入场')
  await page.getByRole('button', { name: '保存周复盘' }).click()
  await expect(page.getByText('周期复盘已保存')).toBeVisible()

  await page.getByRole('button', { name: '交易月', exact: true }).click()
  await page.getByLabel('交易习惯').fill('盘中等待确认')
  await page.getByRole('button', { name: '保存月复盘' }).click()
  await expect(page.getByText('周期复盘已保存')).toBeVisible()
  await page.reload()
  await expect(page.getByLabel('交易习惯')).toHaveValue('盘中等待确认')

  await page.goto('/trade-journal?tab=reviews&day=2026-12-02')
  await page.getByLabel('错过的机会').fill('观察但无成交')
  await page.getByRole('button', { name: '保存日复盘' }).click()
  await expect(page.getByText('周期复盘已保存')).toBeVisible()
  await page.reload()
  await expect(page.getByLabel('错过的机会')).toHaveValue('观察但无成交')
  const assigned = new URLSearchParams({
    tab: 'cases', caseMode: 'fills', day: '2026-11-30', fillSource: 'SIMNOW',
    fillScope: account, fillId: '2026-11-30:SHFE:journal-open',
  })
  await page.goto('/trade-journal?' + assigned)
  await expect(page.getByRole('button', { name: '建案例并归案' })).toHaveCount(0)
  await page.getByRole('link', { name: '查看归档案例' }).click()
  await expect(page.getByText(title, { exact: true })).toBeVisible()
  expect(new URL(page.url()).pathname).toBe(new URL(casePath).pathname)
  expect(consoleErrors).toEqual([])
})

const journalDay = '2026-11-30'
const journalVersion = { component_version: '0.1.2' }
const caseRows = (prefix, product, trading_day = journalDay) => Array.from({ length: 50 }, (_, index) => ({
  id: prefix + '-' + index, title: prefix + ' 案例 ' + index, trading_day, product,
  contract: product + '2701', direction: 'LONG', closed: false, reviewed: false, tags: [],
}))

test('keeps case filters, pagination and scroll when returning from a case and between periods', async ({ page }) => {
  const dayCases = caseRows('日', 'RB')
  const weekCases = caseRows('周', 'CU')
  const monthCases = caseRows('月', 'AG')
  await page.route(/\/api\/v1\/trade-journal(?:\/|\?|$)/, async route => {
    const { pathname, searchParams } = new URL(route.request().url())
    if (pathname.endsWith('/library')) return route.fulfill({ json: { ...journalVersion, tags: [], entries: [] } })
    if (pathname.includes('/cases/')) return route.fulfill({ json: {
      ...journalVersion, case: { ...dayCases[19], version: 1, review: null }, plan: null, timeline: [],
    } })
    const period = searchParams.get('period')
    const cases = period === 'week' ? weekCases : period === 'month' ? monthCases : dayCases
    return route.fulfill({ json: { ...journalVersion, plans: [], cases, summary: null, next_offset: null } })
  })
  await page.goto('/trade-journal?tab=cases&day=' + journalDay + '&caseProduct=RB&caseOffset=50')
  const viewport = page.locator('.ws-content')
  const readPosition = () => viewport.evaluate(element => element.scrollTop)
  const scroll = top => viewport.evaluate((element, value) => { element.scrollTop = value }, top)
  const open = page.getByRole('link', { name: '日 案例 19', exact: true })
  await open.scrollIntoViewIfNeeded()
  const dayPosition = await readPosition()
  expect(dayPosition).toBeGreaterThan(100)
  await open.click()
  await page.getByRole('button', { name: '研究对照', exact: true }).click()
  await expect(page.getByRole('heading', { name: '关联来源证据' })).toBeVisible()
  await page.goBack()
  await expect(page.getByRole('heading', { name: '行情回放', exact: true })).toBeVisible()
  await page.getByRole('link', { name: '← 交易复盘' }).click()
  await expect(page.getByLabel('品种', { exact: true })).toHaveValue('RB')
  await expect(page.getByRole('button', { name: '上一页' })).toBeEnabled()
  await expect.poll(readPosition).toBe(dayPosition)

  // Dispatch the toolbar clicks without scrolling them into view first.
  await page.getByRole('button', { name: '交易周', exact: true }).dispatchEvent('click')
  await expect(page.getByRole('link', { name: '周 案例 19', exact: true })).toBeVisible()
  await page.getByLabel('品种', { exact: true }).fill('CU')
  await page.getByRole('button', { name: '筛选', exact: true }).click()
  await expect(page).toHaveURL(/caseProduct=CU/)
  await expect(page.getByRole('link', { name: '周 案例 19', exact: true })).toBeVisible()
  await scroll(650)
  expect(await readPosition()).toBe(650)
  await page.getByRole('button', { name: '交易月', exact: true }).dispatchEvent('click')
  await expect(page.getByRole('link', { name: '月 案例 19', exact: true })).toBeVisible()
  await page.getByLabel('品种', { exact: true }).fill('AG')
  await page.getByRole('button', { name: '筛选', exact: true }).click()
  await expect(page).toHaveURL(/caseProduct=AG/)
  await expect(page.getByRole('link', { name: '月 案例 19', exact: true })).toBeVisible()
  await scroll(950)
  expect(await readPosition()).toBe(950)
  await page.getByRole('button', { name: '交易日', exact: true }).dispatchEvent('click')
  await expect(page.getByLabel('品种', { exact: true })).toHaveValue('RB')
  await expect(page.getByRole('button', { name: '上一页' })).toBeEnabled()
  await expect.poll(readPosition).toBe(dayPosition)
  await page.getByRole('button', { name: '交易周', exact: true }).dispatchEvent('click')
  await expect(page.getByLabel('品种', { exact: true })).toHaveValue('CU')
  await expect.poll(readPosition).toBe(650)
  await page.getByRole('button', { name: '交易月', exact: true }).dispatchEvent('click')
  await expect(page.getByLabel('品种', { exact: true })).toHaveValue('AG')
  await expect.poll(readPosition).toBe(950)
})

test('opens the newly corrected research evidence and shows its recorded reason', async ({ page }) => {
  const row = { ...caseRows('样本', 'RB')[0], id: 'case-1' }
  const event = {
    id: 'comparison-1', kind: 'COMPARISON', source: 'NEWOW_REFERENCE',
    occurred_at: '2026-11-30T01:05:00Z', recorded_at: '2026-11-30T01:06:00Z',
    trading_day: journalDay, scope: 'model', native_id: 'reference-1', removed_at: null, removal_reason: null,
    evidence: { contract: row.contract, price: '3000', exit_price: '3005', reference_return: '0.1%' },
  }
  await page.route(/\/api\/v1\/trade-journal(?:\/|\?|$)/, async route => {
    const { pathname } = new URL(route.request().url())
    if (pathname.endsWith('/removal')) {
      expect(route.request().method()).toBe('PUT')
      expect(route.request().postDataJSON()).toEqual({ reason: '合约关联更正' })
      event.removed_at = '2026-11-30T02:00:00Z'
      event.removal_reason = '合约关联更正'
      return route.fulfill({ json: journalVersion })
    }
    if (pathname.endsWith('/case-1')) return route.fulfill({ json: {
      ...journalVersion, case: { ...row, version: 1, review: null }, plan: null, timeline: [event],
    } })
    if (pathname.endsWith('/library')) return route.fulfill({ json: { ...journalVersion, tags: [], entries: [] } })
    return route.fulfill({ json: { ...journalVersion, plans: [], cases: [row], summary: null, next_offset: null } })
  })
  await page.goto('/trade-journal/case-1?tab=cases&caseView=research&day=' + journalDay)
  await page.getByRole('button', { name: '撤销关联', exact: true }).click()
  await page.getByLabel('更正原因', { exact: true }).fill('合约关联更正')
  await page.getByRole('button', { name: '确认撤销', exact: true }).click()
  await expect(page.getByText('已撤销关联或记录')).toBeVisible()
  await expect(page.getByText('合约关联更正')).toHaveCount(0)
  await page.getByRole('button', { name: '查看更正记录', exact: true }).click()
  await expect(page.getByLabel('显示更正记录')).toBeChecked()
  const corrected = page.locator('#journal-event-comparison-1')
  await expect(corrected).toContainText('合约关联更正')
  await expect(corrected).toBeFocused()
})
