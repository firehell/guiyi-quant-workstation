import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

import { lastWorkstationChart } from '@/utils/workstationRoutes'
import { formalOperationsUrl } from '@/utils/formalOperations'
import { retiredMarketChartQuery, retiredTradeArchiveIdentity } from '@/utils/marketDetailRoute'

/** 应用路由表：Market 工作台；meta.title 供导航使用 */
const routes: RouteRecordRaw[] = [
  {
    path: '/',
    component: () => import('@/layouts/MainLayout.vue'),
    redirect: () => lastWorkstationChart(),
    children: [
      { path: 'workstation', name: 'operations', component: () => import('@/pages/workstation/OperationsPage.vue'), meta: { title: '运行总览' } },
      { path: 'strategies/:strategyId?', name: 'strategies', component: () => import('@/pages/workstation/StrategyCenterPage.vue'), meta: { title: '策略中心' } },
      { path: 'backtests/:runId?', name: 'backtests', component: () => import('@/pages/workstation/BacktestCenterPage.vue'), meta: { title: '回测中心' } },
      { path: 'simulations/evidence', name: 'simulation-evidence', component: () => import('@/pages/workstation/SimulationEvidencePage.vue'), meta: { title: '账户证据' } },
      {
        path: 'simulations',
        name: 'simulations',
        component: () => import('@/pages/workstation/SimulationCenterPage.vue'),
        meta: { title: '模拟交易' },
      },
      { path: 'trade-journal/:caseId?', name: 'trade-journal', component: () => import('@/pages/workstation/TradeJournalPage.vue'), meta: { title: '交易复盘' } },
      { path: 'research/statistics/:taskId?', name: 'statistics-research', component: () => import('@/pages/workstation/ResearchPage.vue'), meta: { title: '研究中心' } },
      { path: 'research', name: 'research', component: () => import('@/pages/workstation/ResearchPage.vue'), meta: { title: '研究中心' } },
      {
        path: 'market',
        name: 'market',
        beforeEnter: to => to.query.tab === 'simulation' ? { name: 'simulations' } : undefined,
        component: () => import('@/pages/market/index.vue'),
        meta: { title: '我的看盘' },
      },
      {
        path: 'market/chart',
        name: 'market-chart',
        beforeEnter: to => Object.keys(to.query).length === 0 ? lastWorkstationChart() : undefined,
        component: () => import('@/pages/market/chart.vue'),
        meta: { title: '我的看盘' },
      },
      { path: 'system', name: 'system', component: () => import('@/pages/workstation/DataSystemPage.vue'), meta: { title: '数据与系统' } },
      { path: 'research/subing-decision', name: 'subing-decision', component: () => import('@/pages/research/SubingDecisionPage.vue'), meta: { title: '苏冰决策' } },
      {
        path: ':pathMatch(.*)*',
        name: 'not-found',
        component: () => import('@/pages/NotFound.vue'),
        meta: { title: '页面不存在' },
      },
    ],
  },
]

/** Vue Router 实例，使用 HTML5 History 模式 */
export const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach(to => {
  if (to.name === 'simulations') {
    if (to.query.source === 'paper') return { name: 'subing-decision', query: { mode: 'history' }, replace: true }
    if (to.query.source !== undefined && to.query.source !== 'overview' && to.query.source !== 'htdy-paper' && to.query.source !== 'option-paper') return { name: 'simulations', query: { ...to.query, source: undefined }, hash: to.hash, replace: true }
  }
  if (to.name === 'backtests' && !to.params.runId && to.query.view === 'htdy-portfolios') {
    return { name: 'statistics-research', query: to.query, hash: to.hash, replace: true }
  }
  if (to.name === 'market-chart' && !retiredTradeArchiveIdentity(to.query)) {
    const query = retiredMarketChartQuery(to.query)
    if (JSON.stringify(query) !== JSON.stringify(to.query)) return { name: to.name, query, hash: to.hash, replace: true }
  }
  if (to.name === 'market' && (to.query.panel === 'messages' || to.query.tab === 'messages')) return { name: 'market', replace: true }
  const destination = formalOperationsUrl(import.meta.env.MODE, to.name, to.hash, to.query)
  if (destination) {
    window.location.replace(destination)
    return false
  }
})
