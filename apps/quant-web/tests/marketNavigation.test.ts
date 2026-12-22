import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')

test('home and detail share one global market navigation and one product selector', () => {
  const homeHeader = read('../src/components/market/MarketHomeHeader.vue')
  const detailPage = read('../src/pages/market/MarketDetailPage.vue')
  const navigation = read('../src/layouts/MainLayout.vue')
  const pages = read('../src/utils/workstationNavigation.ts')

  assert.match(homeHeader, /<MarketNavigation/)
  assert.match(homeHeader, /<ProductSelector/)
  assert.match(detailPage, /<MarketNavigation/)
  assert.match(detailPage, /<ProductSelector|MarketDetailViewNav/)
  assert.deepEqual([...pages.matchAll(/title: '([^']+)'/g)].map(match => match[1]), ['看盘', '交易', '复盘', '研究'])
  for (const label of ['运行总览', '数据与系统']) assert.ok(navigation.includes('aria-label="' + label + '"'))
  assert.match(navigation, /aria-label="工作站主导航"/)
  assert.doesNotMatch(navigation, /panel=messages/)
  assert.doesNotMatch(homeHeader, /v-for="item in views"/)
  assert.doesNotMatch(homeHeader, /market-home-view-products/)
})

test('detail separates the workstation Newow view and backtest comparison from page references', () => {
  const source = read('../src/components/market/detail/MarketDetailViewNav.vue')
  const page = read('../src/pages/market/MarketDetailPage.vue')
  assert.match(source, /aria-label="分析选项"/)
  assert.match(source, /@click="chooseNewowReference">\{\{ afterMarket \|\| marketFoundation \? '牛哇' : '牛哇参考' \}\}<\/button>/)
  assert.match(source, /v-if="afterMarket \|\| marketFoundation"[^>]+@click="openAiAnalysis">回测比较<\/button>/)
  assert.match(source, /v-else[^>]+@click="openAiAnalysis">页面比较<\/button>/)
  for (const label of ['趋势', '震荡', '双策略', '主升浪']) assert.match(source, new RegExp(`label: '${label}'`))
  assert.match(page, /<ContractStrip/)
  assert.equal((source.match(/<DetailChartToolbar/g) ?? []).length, 1)
  const toolbar = read('../src/components/market/detail/DetailChartToolbar.vue')
  assert.equal((toolbar.match(/aria-label="周期"/g) ?? []).length, 1)
})

test('Market Home renders the complete filtered list without a fake load-more footer', () => {
  const page = read('../src/pages/market/index.vue')
  const styles = read('../src/styles/marketHome.css')
  assert.doesNotMatch(page, /已显示|向下滚动查看更多|market-home-list-footer/)
  assert.doesNotMatch(styles, /market-home-list-footer/)
})

test('the top bar is the only product identity header above the chart', () => {
  const quote = read('../src/components/market/detail/MarketDetailQuoteHeader.vue')
  assert.doesNotMatch(quote, /<h1>|header\.productName/)
  assert.match(quote, /quote-header__primary/)
})

test('detail top bar names return and record destinations explicitly', () => {
  const source = read('../src/components/market/detail/MarketDetailTopBar.vue')
  assert.match(source, /返回市场/)
  assert.match(source, /historyLabel/)
  assert.doesNotMatch(source, /aria-label="返回"/)
})

test('home uses the ordinary quote board, scanner and contract list', () => {
  const page = read('../src/pages/market/index.vue')
  assert.match(page, /<MarketHomeQuoteBoard/)
  assert.match(page, /<MarketHomeScanner/)
  assert.match(page, /<MarketHomeContracts/)
  assert.doesNotMatch(page, /MarketHomeStrategyCards|MarketHomeMessages/)
  assert.doesNotMatch(page, /MarketHomeTable|MarketHomeMobileList|MarketHomeLegend/)
})
