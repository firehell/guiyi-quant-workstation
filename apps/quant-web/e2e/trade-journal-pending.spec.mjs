import { expect, test } from '@playwright/test'

const day = '2026-11-30'
const subing = 'SUBING_PAPER'
const four = 'HTDY_LOCAL_PAPER'
const run = { [subing]: 'subing:active', [four]: 'four-644:active' }
const version = { component_version: '0.1.3' }
const sample = {
  trading_day: day, occurred_at: '2026-11-27T21:09:33+08:00', contract: 'OI2701', native_id: '1234567890123456789',
  direction: 'SHORT', action: 'CLOSETODAY', quantity: 2, price: '9000.25', fee: '6.00', execution_cost: '4.00',
  commission: '2.00', role: 'EXIT', signal: 'signal-11', case_id: null,
}
const earlier = { ...sample, trading_day: '2026-11-27', occurred_at: '2026-11-27T06:46:00Z',
  direction: 'LONG', contract: 'JM2701', action: 'OPEN', native_id: 'jm:1', decision_id: 'decision-1' }
const closed = { id: 'older-case', title: '跨日持仓', product: 'OI', trading_day: '2026-10-08', contract: 'OI2701',
  direction: 'SHORT', closed: true, reviewed: false, tags: [] }
const pending = (source, items) => ({ ...version, source, scope: run[source], items, status: items.length ? 'AVAILABLE' : 'VERIFIED_EMPTY',
  total: items.length, matched_total: items.length, next_offset: null })
const target = '/trade-journal?tab=cases&caseMode=fills&day=' + day + '&fillSource=' + four + '&fillScope=' + encodeURIComponent(run[four]) + '&fillId=' + sample.native_id

async function journal(page, serve) {
  const writes = [], reads = [], errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const request = route.request()
    const { pathname, searchParams } = new URL(request.url())
    const query = Object.fromEntries(searchParams)
    if (request.method() !== 'GET') {
      writes.push({ pathname, body: request.postDataJSON(), key: request.headers()['idempotency-key'] })
      return route.fulfill({ json: version })
    }
    reads.push({ pathname, query })
    const custom = await serve?.(pathname, query)
    if (custom === false) return route.fulfill({ status: 503, json: {} })
    if (custom) return route.fulfill({ json: custom })
    if (pathname.endsWith('/pending')) return route.fulfill({ json: pending(query.source, [query.source === four ? sample : earlier]) })
    if (pathname.endsWith('/unreviewed')) return route.fulfill({ json: { ...version, items: [closed], total: 1, next_offset: null } })
    if (pathname.endsWith('/trade-journal')) return route.fulfill({ json: { ...version, plans: [], cases: [], summary: null, next_offset: null } })
    if (pathname.endsWith('/library')) return route.fulfill({ json: { ...version, tags: [], entries: [] } })
    if (pathname.includes('/cases/')) return route.fulfill({ json: {
      ...version, case: { ...closed, id: pathname.split('/').pop(), version: 1, review: null }, timeline: [], plan: null,
    } })
    if (pathname.endsWith('/fills')) return route.fulfill({ json: { ...version, status: 'AVAILABLE', scope: run[four], scopes: [run[four]],
      items: [sample, { ...sample, native_id: '11', contract: 'EB2705' }], matching_cases: [closed] } })
    if (pathname.endsWith('/market/bars/page')) return route.fulfill({ json: { request: query, bars: [8, 9, 10].map(minute => ({
      bar_end: new Date(Date.UTC(2026, 10, 27, 13, minute)).toISOString(), trading_day: day, open: 9010, high: 9015,
      low: 9002, close: 9005, volume: 2, turnover: null, open_interest: null,
    })) } })
    return route.fulfill({ json: {} })
  })
  return { writes, reads, errors }
}

test('default combines both runs and replays the physical contract before confirming one matching case', async ({ page }) => {
  const { writes, reads, errors } = await journal(page)
  await page.goto('/trade-journal')
  const nav = page.getByRole('navigation', { name: '交易复盘栏目' })
  await expect(nav.getByRole('button')).toHaveText(['待复盘', '交易案例', '复盘总结'])
  await expect(nav.getByRole('button', { name: '待复盘' })).toHaveAttribute('aria-pressed', 'true')
  const queue = page.getByRole('region', { name: '未归案成交' })
  await expect(queue.getByRole('link')).toHaveCount(2)
  await expect(queue.getByRole('link').first()).toContainText('OI2701')
  await expect(queue.getByRole('link').last()).toContainText('JM2701')
  await expect(page.getByRole('region', { name: '已结案待评价' })).toContainText('跨日持仓')
  expect(reads.filter(row => row.pathname.endsWith('/pending')).map(row => row.query.source).sort()).toEqual([four, subing])
  expect(reads.filter(row => row.pathname.endsWith('/pending')).every(row => !row.query.day)).toBe(true)
  await page.setViewportSize({ width: 390, height: 820 })
  const width = () => page.locator('.ws-content').evaluate(el => el.scrollWidth - el.clientWidth)
  expect(await width()).toBeLessThanOrEqual(1)
  await queue.getByRole('link').first().click()
  await expect(page.getByRole('img', { name: 'OI2701 分钟成交回放' }).locator('canvas').first()).toBeVisible()
  await expect(page.getByText(/显示最近 2 根已完成 K 线/)).toBeVisible()
  await expect(page.getByText('成交费用 6.00 元（含独立滑点）')).toBeVisible()
  await expect(page.getByText('手续费 2.00 元 · 独立滑点 4.00 元')).toBeVisible()
  await expect(page.getByText('信号 signal-11')).toBeVisible()
  await expect(page.getByText(/EB2705/)).toHaveCount(0)
  expect(await width()).toBeLessThanOrEqual(1)
  expect(reads.find(row => row.pathname.endsWith('/fills')).query).toEqual({ source: four, day, scope: run[four], native_id: sample.native_id })
  expect(reads.find(row => row.pathname.endsWith('/market/bars/page')).query).toMatchObject({
    contract: 'OI2701', frequency: '1m', series_kind: 'contract', before: '2026-11-27T13:09:00.000Z', inclusive_before: 'true',
  })
  await page.getByLabel('归入已有案例').selectOption(closed.id)
  expect(writes).toEqual([])
  await page.getByRole('button', { name: '确认归入案例' }).click()
  await expect(page.getByText('成交已归入案例')).toBeVisible()
  expect(writes).toHaveLength(1)
  expect(writes[0].pathname).toContain('/cases/older-case/links/')
  expect(writes[0].body).toEqual({ source: four, scope: run[four], native_id: sample.native_id, trading_day: day })
  expect(writes[0].key).toBeTruthy()
  expect(errors).toEqual([])
})

test('new case pins original trading day, side and contract even if the replay is unavailable', async ({ page }) => {
  const { writes } = await journal(page, path => path.endsWith('/market/bars/page') ? false : null)
  await page.goto(target)
  await expect(page.getByText(/此时点的历史行情暂时无法读取/)).toBeVisible()
  await page.getByRole('button', { name: '建案例并归案' }).click()
  await expect(page.getByLabel('物理合约')).toBeDisabled()
  await expect(page.getByLabel('持仓方向')).toHaveValue('SHORT')
  await expect(page.getByLabel('交易日', { exact: true })).toHaveValue(day)
  await page.getByLabel('案例标题').fill('夜盘新案例')
  expect(writes).toEqual([])
  await page.getByRole('button', { name: '确认建立案例并归案' }).click()
  await expect(page.getByText('案例已建立，成交已归案')).toBeVisible()
  expect(writes).toHaveLength(2)
  expect(writes[0].body).toMatchObject({ trading_day: day, contract: sample.contract, direction: sample.direction, title: '夜盘新案例' })
  expect(writes[1].pathname).toContain(writes[0].pathname.replace('/create', '/links/'))
  expect(writes[1].body).toEqual({ source: four, scope: run[four], native_id: sample.native_id, trading_day: day })
})

test('failed, empty, already assigned and unverified accounts stay distinct and filters persist', async ({ page }) => {
  let mode = 'failure'
  const { reads, writes } = await journal(page, (path, query) => {
    if (!path.endsWith('/pending')) return
    if (mode === 'failure') return query.source === four ? false : null
    if (mode === 'empty') return { ...pending(query.source, []), matched_total: query.source === four ? 2 : 0 }
    return { ...pending(query.source, []), status: 'NO_EVIDENCE', total: null, matched_total: null }
  })
  await page.goto('/trade-journal?tab=pending&product=JM')
  await expect(page.getByRole('link', { name: /JM2701/ })).toBeVisible()
  await expect(page.getByText('成交读取失败')).toBeVisible()
  await expect(page.getByLabel('品种')).toHaveValue('JM')
  mode = 'empty'
  await page.getByRole('button', { name: '清空筛选' }).click()
  await expect(page.getByText('2 笔已全部归案')).toBeVisible()
  await expect(page.getByText('已核验无成交')).toBeVisible()
  mode = 'missing'
  await page.getByLabel('来源账户').selectOption(four)
  await page.getByLabel('品种').fill('oi')
  await page.getByLabel('交易日', { exact: true }).fill(day)
  await page.getByRole('button', { name: '筛选', exact: true }).click()
  await expect(page.getByText('缺少可核验证据')).toBeVisible()
  await page.reload()
  await expect(page.getByLabel('来源账户')).toHaveValue(four)
  await expect(page.getByText('缺少可核验证据')).toBeVisible()
  await expect(page.getByText('0 笔待归案')).toHaveCount(0)
  const filtered = reads.filter(row => row.query.day === day && row.pathname.endsWith('/pending'))
  expect(filtered).toHaveLength(2)
  for (const { query } of filtered) expect(query).toMatchObject({ day, product: 'OI', source: four })
  await page.getByRole('link', { name: /去评价/ }).click()
  await expect(page.getByRole('heading', { name: '案例复盘' })).toBeVisible()
  await page.getByRole('link', { name: '← 交易复盘' }).click()
  await expect(page.getByLabel('来源账户')).toHaveValue(four)
  expect(writes).toEqual([])
})

test('paging merges both source prefixes and preserves native order at ties', async ({ page }) => {
  const { reads } = await journal(page, (path, query) => {
    if (!path.endsWith('/pending')) return
    const start = Number(query.offset), total = 22, count = Math.min(total - start, Number(query.limit))
    const items = Array.from({ length: count }, (_, index) => ({
      ...sample, occurred_at: new Date(Date.UTC(2026, 10, 27, 13, 30 - start - index)).toISOString(),
      native_id: String(100 - start - index),
    }))
    return { ...pending(query.source, items), total, matched_total: total, next_offset: start + count === total ? null : start + count }
  })
  await page.goto('/trade-journal')
  const queue = page.getByRole('region', { name: '未归案成交' })
  const links = queue.getByRole('link')
  const next = queue.getByRole('button', { name: '下一页' })
  await expect(next).toBeEnabled()
  const identities = () => links.evaluateAll(elements => elements.map(el => {
    const p = new URL(el.href).searchParams
    return p.get('fillSource') + ':' + p.get('fillId')
  }))
  const first = await identities()
  await next.click()
  await expect(queue.getByText('第 2 页')).toBeVisible()
  const second = await identities()
  await next.click()
  await expect(queue.getByText('第 3 页')).toBeVisible()
  const last = await identities()
  expect([...first, ...second, ...last]).toEqual(Array.from({ length: 22 }, (_, i) => [subing + ':' + (100 - i), four + ':' + (100 - i)]).flat())
  await queue.getByRole('button', { name: '上一页' }).click()
  await expect(queue.getByText('第 2 页')).toBeVisible()
  expect(await identities()).toEqual(second)
  expect(reads.filter(row => row.pathname.endsWith('/pending'))).toHaveLength(4)
})

test('invalid source, ledger sequence or returned trading day cannot offer archiving', async ({ page }) => {
  const { reads, writes } = await journal(page, path => path.endsWith('/fills') ? {
    scope: run[four], scopes: [run[four]], status: 'AVAILABLE', items: [{ ...sample, trading_day: '2026-11-27' }],
  } : null)
  for (const url of [target.replace(four, 'BAD'), target.replace(sample.native_id, '0'),
    '/trade-journal?tab=cases&caseMode=fills&fillSource=BAD']) {
    await page.goto(url)
    await expect(page.getByText(/指定成交缺少有效/)).toBeVisible()
    await expect(page.getByRole('button', { name: '建案例并归案' })).toHaveCount(0)
  }
  expect(reads.filter(row => row.pathname.endsWith('/fills'))).toEqual([])
  await page.goto(target)
  await expect(page.getByText(/成交身份或交易日无法核验/)).toBeVisible()
  await expect(page.getByRole('button', { name: '建案例并归案' })).toHaveCount(0)
  expect(writes).toEqual([])
})

test('a link conflict after creation leaves the case open for recovery without claiming assignment', async ({ page }) => {
  const { writes } = await journal(page)
  let failedLink = ''
  await page.route(url => url.pathname.includes('/trade-journal/cases/') && url.pathname.includes('/links/'), route => {
    failedLink = new URL(route.request().url()).pathname
    return route.fulfill({ status: 409, json: { detail: { code: 'JOURNAL_EVIDENCE_ALREADY_LINKED' } } })
  })
  await page.goto(target)
  await page.getByRole('button', { name: '建案例并归案' }).click()
  await page.getByRole('button', { name: '确认建立案例并归案' }).click()
  await expect(page.getByRole('alert')).toContainText('案例已建立，成交关联未完成')
  await expect(page.getByText('案例已建立，成交已归案')).toHaveCount(0)
  await expect(page.getByRole('button', { name: '成交记录', exact: true })).toBeVisible()
  expect(writes).toHaveLength(1)
  expect(failedLink).toContain(writes[0].pathname.replace('/create', '/links/'))
})

test('a missing historical partition keeps the original execution and never substitutes a live quote', async ({ page }) => {
  const { writes } = await journal(page)
  await page.route('**/api/v1/market/bars/page?**', route => route.fulfill({
    status: 409, json: { detail: { code: 'DATASET_OR_PARTITION_MISSING' } },
  }))
  await page.goto(target)
  await expect(page.getByText(/实月分钟行情尚未入库或分区缺失/)).toBeVisible()
  await expect(page.getByText('指定成交 ' + sample.native_id)).toBeVisible()
  await expect(page.locator('.replay canvas')).toHaveCount(0)
  expect(writes).toEqual([])
})

test('returning to pending while a link is saving refreshes the account after confirmation', async ({ page }) => {
  let linked = false, release
  const delay = new Promise(resolve => { release = resolve })
  const { reads } = await journal(page, (path, query) => {
    if (linked && path.endsWith('/pending') && query.source === four) return { ...pending(four, []), matched_total: 1 }
  })
  await page.route('**/cases/older-case/links/*', async route => {
    await delay
    linked = true
    await route.fulfill({ json: version })
  })
  await page.goto(target)
  await page.getByLabel('归入已有案例').selectOption(closed.id)
  const sent = page.waitForRequest('**/cases/older-case/links/*')
  await page.getByRole('button', { name: '确认归入案例' }).click()
  await sent
  await page.getByRole('button', { name: '待复盘', exact: true }).click()
  await expect(page.getByText('OI2701', { exact: true })).toBeVisible()
  release()
  await expect.poll(() => reads.filter(row => row.pathname.endsWith('/pending') && row.query.source === four).length).toBe(2)
  await expect(page.getByText('OI2701', { exact: true })).toHaveCount(0)
  await expect(page.getByText('成交已归入案例')).toHaveCount(0)
  await expect(page.getByText('JM2701', { exact: true })).toBeVisible()
})

test('calendar reads and pages the selected source and Run before rendering any daily cases', async ({ page }) => {
  const { reads } = await journal(page, (path, query) => {
    if (path.endsWith('/calendar')) return { ...version, scope: run[four], scopes: [run[four]], days: {},
      cases: [{ day, id: closed.id, closed: true, reviewed: false }], latest_day: day, status: 'AVAILABLE' }
    if (path.endsWith('/trade-journal')) return { ...version, plans: [], summary: null,
      cases: [{ ...closed, title: query.offset === '50' ? '后续记录' : '跨日持仓' }], next_offset: query.offset === '50' ? null : 50 }
  })
  await page.goto('/trade-journal?tab=overview&source=' + four + '&day=' + day)
  await expect(page.getByRole('link', { name: closed.title })).toBeVisible()
  await page.getByRole('button', { name: '下一页' }).click()
  await expect(page.getByRole('link', { name: '后续记录' })).toBeVisible()
  expect(reads.filter(row => row.pathname.endsWith('/trade-journal')).map(({ query }) =>
    [query.source, query.scope, query.offset])).toEqual([[four, run[four], '0'], [four, run[four], '50']])
})
